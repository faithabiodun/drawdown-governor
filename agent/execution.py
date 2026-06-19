"""Trust Wallet Agent Kit (TWAK) wrappers — agent-wallet mode.

The agent signs and submits its own swaps on BSC with no per-transaction approval.
TWAK rule limits (per-asset cap, allowed token list, per-trade ceiling) are a hard
floor configured upfront: even with a bug here, TWAK caps the damage. Belt and
suspenders on the drawdown gate.

TODO(live-docs): confirm the exact `twak` CLI flags / SDK calls against the live
Trust Wallet Agent Kit docs. The wrappers below shell out to the documented CLI;
adjust argument names once verified. `mock=True` routes everything through an
in-memory paper portfolio for the 48h dry run.
"""
from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class Twak:
    stable: str = "USDT"
    mock: bool = False
    # Price source for the mock paper model only: maps token -> USD price.
    # Must return 1.0 for the stable. Ignored when mock is False.
    price_fn: Optional[Callable[[str], float]] = None
    # mock paper portfolio
    _paper: dict[str, float] = field(default_factory=lambda: {"USDT": 0.0})

    # ---- reads ----------------------------------------------------------------
    def portfolio(self) -> dict[str, float]:
        """Holdings as {token: quantity}. Source of truth for equity + restart recovery."""
        if self.mock:
            return dict(self._paper)
        return self._json("twak wallet portfolio")

    def price(self, token: str) -> float:
        if self.mock:
            raise RuntimeError("In mock mode, take marks from CmcClient.quotes(), not TWAK.")
        return float(self._json(f"twak price {shlex.quote(token)}")["price"])

    def quote(self, amount: float, frm: str, to: str) -> dict:
        """Cost/slippage estimate for the cost gate (no execution)."""
        if self.mock:
            # Flat simulated cost model for the dry run: 0.25% fee + spread + slippage.
            return {"price_impact": 0.0025, "fee": 0.0025}
        return self._json(
            f"twak swap {amount} {shlex.quote(frm)} {shlex.quote(to)} --quote-only"
        )

    # ---- writes ---------------------------------------------------------------
    def swap(self, amount: float, frm: str, to: str) -> dict:
        """Execute one rebalance leg on BSC. `amount` is denominated in `frm` units.
        Returns {'tx_hash': ..., 'received': ...} (received in `to` units)."""
        if self.mock:
            return self._paper_swap(amount, frm, to)
        return self._json(f"twak swap {amount} {shlex.quote(frm)} {shlex.quote(to)}")

    # ---- internals ------------------------------------------------------------
    def _json(self, cmd: str) -> dict:
        out = subprocess.run(
            shlex.split(cmd) + ["--json"],
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(out.stdout)

    def _paper_swap(self, amount: float, frm: str, to: str) -> dict:
        # amount is denominated in `frm` units. Convert to `to` units via the price
        # function, then apply the same flat cost as quote().
        if self.price_fn is None:
            raise RuntimeError("mock swap needs price_fn to convert between token units")
        cost = self.quote(amount, frm, to)
        p_frm, p_to = self.price_fn(frm), self.price_fn(to)
        self._paper[frm] = self._paper.get(frm, 0.0) - amount
        received = amount * (p_frm / p_to) * (1 - cost["fee"] - cost["price_impact"])
        self._paper[to] = self._paper.get(to, 0.0) + received
        return {"tx_hash": "MOCK", "received": received}
