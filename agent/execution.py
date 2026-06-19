"""Trust Wallet Agent Kit (TWAK) wrappers — agent-wallet mode.

Real path shells out to the `twak` CLI (npm i -g @trustwallet/cli) with --json:

    twak wallet portfolio --chains bsc --json
    twak swap <amt> <FROM> <TO> --chain bsc --quote-only --json   # cost gate
    twak swap <amt> <FROM> <TO> --chain bsc --json                # execute

`amount` is denominated in FROM units: a buy spends `notional` USDT into the token,
a sell sends `qty` of the token back to USDT. The wallet password comes from the
TWAK_WALLET_PASSWORD env var / OS keychain — never passed on the command line.

TWAK rule limits (per-asset cap, allowed token list, per-trade ceiling) are configured
upfront in the TWAK dashboard and are a hard floor: even a bug here can't exceed them.

`mock=True` routes everything through an in-memory paper portfolio for the dry run.

VERIFY-WITH-KEY: the quote/portfolio field names in `_parse_*` follow the documented
--json shapes; confirm against a live `twak ... --json` run before the window.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Optional

from .net import with_retries
from .obs import log


class SwapError(RuntimeError):
    """A swap leg failed. Surfaced to the loop so it does not record a fill or
    advance the trade count. Never auto-retried (double-execution risk)."""


@dataclass
class Twak:
    stable: str = "USDT"
    chain: str = "bsc"
    slippage_pct: float = 1.0
    read_timeout: float = 30.0
    swap_timeout: float = 120.0
    mock: bool = False
    # Price source for the mock paper model only: maps token -> USD price (stable = 1).
    price_fn: Optional[Callable[[str], float]] = None
    _paper: dict[str, float] = field(default_factory=lambda: {"USDT": 0.0})

    # ---- reads (idempotent: safe to retry) ------------------------------------
    def portfolio(self) -> dict[str, float]:
        """Holdings as {token: quantity} on the configured chain. Source of truth
        for equity and restart recovery."""
        if self.mock:
            return dict(self._paper)
        raw = with_retries(
            lambda: self._cli(["wallet", "portfolio", "--chains", self.chain], self.read_timeout),
            label="twak.portfolio",
        )
        return self._parse_portfolio(raw)

    def quote(self, amount: float, frm: str, to: str) -> dict:
        """Cost/slippage estimate for the cost gate (no execution).
        Returns {'fee': frac, 'price_impact': frac}."""
        if self.mock:
            return {"price_impact": 0.0025, "fee": 0.0025}
        raw = with_retries(
            lambda: self._cli(self._swap_args(amount, frm, to) + ["--quote-only"], self.read_timeout),
            label="twak.quote",
        )
        return self._parse_quote(raw)

    # ---- writes (single attempt: NEVER retried) -------------------------------
    def swap(self, amount: float, frm: str, to: str) -> dict:
        """Execute one rebalance leg on BSC. `amount` is in FROM units.
        Returns {'tx_hash': ..., 'received': ...}. Raises SwapError on failure."""
        if self.mock:
            return self._paper_swap(amount, frm, to)
        try:
            raw = self._cli(self._swap_args(amount, frm, to), self.swap_timeout)
        except Exception as e:  # noqa: BLE001
            raise SwapError(f"swap {amount} {frm}->{to} failed: {e}") from e
        tx = raw.get("txHash") or raw.get("transactionHash")
        if not tx:
            raise SwapError(f"swap {amount} {frm}->{to} returned no tx hash: {raw}")
        log().info("swap ok %s %s->%s tx=%s", amount, frm, to, tx)
        return {"tx_hash": tx, "received": raw.get("toAmount") or raw.get("received")}

    # ---- CLI plumbing ---------------------------------------------------------
    def _swap_args(self, amount: float, frm: str, to: str) -> list[str]:
        return ["swap", f"{amount:.10f}".rstrip("0").rstrip("."), frm, to,
                "--chain", self.chain, "--slippage", str(self.slippage_pct)]

    def _cli(self, args: list[str], timeout: float) -> dict:
        try:
            out = subprocess.run(
                ["twak", *args, "--json"],
                check=True, capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"twak {' '.join(args)} exited {e.returncode}: "
                               f"{(e.stderr or '').strip()[:500]}") from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"twak {' '.join(args)} timed out after {timeout}s") from e
        try:
            return json.loads(out.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"twak {' '.join(args)} returned non-JSON: "
                               f"{out.stdout[:300]!r}") from e

    # ---- tolerant parsers (VERIFY-WITH-KEY) -----------------------------------
    def _parse_portfolio(self, data) -> dict[str, float]:
        """portfolio --json -> list of {chain, symbol, available, tokens:[{symbol,balance}]}."""
        rows = data if isinstance(data, list) else data.get("data", data.get("portfolio", []))
        holdings: dict[str, float] = {}
        for row in rows or []:
            if row.get("chain") and row.get("chain") != self.chain:
                continue
            native = row.get("symbol")
            if native:
                holdings[native] = holdings.get(native, 0.0) + float(row.get("available", 0) or 0)
            for tok in row.get("tokens", []) or []:
                sym = tok.get("symbol")
                if sym:
                    holdings[sym] = holdings.get(sym, 0.0) + float(tok.get("balance", 0) or 0)
        return holdings

    def _parse_quote(self, data) -> dict:
        d = data.get("data", data) if isinstance(data, dict) else {}
        impact = d.get("priceImpact", d.get("price_impact", 0.0)) or 0.0
        fee = d.get("feePct", d.get("fee", 0.0)) or 0.0
        # Normalize percent-style values (e.g. 0.3 meaning 0.3%) to fractions if needed.
        impact = float(impact) / 100 if float(impact) > 1 else float(impact)
        fee = float(fee) / 100 if float(fee) > 1 else float(fee)
        return {"price_impact": impact, "fee": fee}

    # ---- mock paper model -----------------------------------------------------
    def _paper_swap(self, amount: float, frm: str, to: str) -> dict:
        if self.price_fn is None:
            raise RuntimeError("mock swap needs price_fn to convert between token units")
        cost = self.quote(amount, frm, to)
        p_frm, p_to = self.price_fn(frm), self.price_fn(to)
        self._paper[frm] = self._paper.get(frm, 0.0) - amount
        received = amount * (p_frm / p_to) * (1 - cost["fee"] - cost["price_impact"])
        self._paper[to] = self._paper.get(to, 0.0) + received
        return {"tx_hash": "MOCK", "received": received}
