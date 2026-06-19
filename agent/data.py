"""CMC AI Agent Hub (MCP) client: quotes, 1h OHLCV, Fear & Greed.

Real path talks to the CMC MCP server (https://mcp.coinmarketcap.com/mcp) over the
streamable-HTTP transport using the official `mcp` Python SDK, authenticating with
the X-CMC-MCP-API-KEY header. Tool names are config-driven because the hub and the
community server differ (cryptoQuotesLatest vs get_crypto_quotes_latest).

Cost discipline: returns come straight from the quotes call (percent_change_24h/7d),
so OHLCV is pulled only for a small ranked candidate pool each cycle, not all 149.

`mock=True` produces deterministic synthetic data with no network, for dry runs/tests.

VERIFY-WITH-KEY: the result-shape parsing below follows CMC's documented quote/OHLCV
JSON. Run `scripts/check_cmc.py` once with a live key to confirm field paths before
the window; adjust `_parse_*` if your tier returns a different envelope.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
from dataclasses import dataclass, field

from .net import with_retries
from .obs import log
from .signal import TokenView


@dataclass
class CmcClient:
    eligible: list[str]
    mock: bool = False
    url: str = "https://mcp.coinmarketcap.com/mcp"
    quote_unit: str = "USD"
    tools: dict = field(default_factory=lambda: {
        "quotes": "cryptoQuotesLatest",
        "ohlcv": "cryptoOhlcvHistorical",
        "fear_greed": "fearAndGreedLatest",
    })
    api_key_env: str = "CMC_MCP_API_KEY"
    timeout: float = 25.0
    _seed: int = 7

    # ---- public interface -----------------------------------------------------
    def market_snapshot(self) -> tuple[dict[str, dict], float]:
        """One round trip's worth of state: per-token quote dict + Fear & Greed.

        Returns ({symbol: {"price", "pct_24h", "pct_7d"}}, fng). Idempotent read,
        so it is retried on transient failure. Tokens with bad/zero prices are
        dropped (never traded on); F&G out of range falls back to neutral.
        """
        if self.mock:
            return self._validate_quotes(self._mock_quotes_full()), float(os.getenv("MOCK_FNG", "55"))
        snap, fng = with_retries(lambda: self._run(self._snapshot()), label="cmc.market_snapshot")
        return self._validate_quotes(snap), self._validate_fng(fng)

    def hourly_for(self, symbols: list[str], count: int = 48) -> dict[str, list[float]]:
        """Recent hourly closes (oldest -> newest) for a bounded set of symbols.
        Series shorter than what vol/EMA need are dropped so the caller skips them."""
        if self.mock:
            raw = {s: self._mock_candles(s, count) for s in symbols}
        else:
            raw = with_retries(lambda: self._run(self._hourly(symbols, count)),
                               label="cmc.hourly_for")
        min_len = max(2, count // 2)
        out = {s: closes for s, closes in raw.items() if len(closes) >= min_len}
        dropped = set(symbols) - set(out)
        if dropped:
            log().warning("OHLCV too short, skipping: %s", ",".join(sorted(dropped)))
        return out

    def quotes(self) -> dict[str, float]:
        """Spot price per eligible token (marks for equity + sizing)."""
        snap, _ = self.market_snapshot()
        return {s: q["price"] for s, q in snap.items()}

    def token_views(self, snapshot: dict[str, dict] | None = None) -> list[TokenView]:
        """Per-token views for ranking, built from the quotes call (no OHLCV)."""
        snap = snapshot if snapshot is not None else self.market_snapshot()[0]
        views: list[TokenView] = []
        for sym in self.eligible:
            q = snap.get(sym)
            if not q:
                continue
            views.append(TokenView(
                symbol=sym,
                price=q["price"],
                ret_24h=q.get("pct_24h", 0.0) / 100.0,
                ret_7d=q.get("pct_7d", 0.0) / 100.0,
                prices_hourly=[],   # filled later only for ranked candidates
            ))
        return views

    # ---- MCP plumbing ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        key = os.getenv(self.api_key_env)
        if not key:
            raise RuntimeError(f"{self.api_key_env} not set — needed for the CMC MCP server")
        return {"X-CMC-MCP-API-KEY": key}

    def _run(self, coro):
        return asyncio.run(coro)

    async def _with_session(self, fn):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        async def _go():
            async with streamablehttp_client(self.url, headers=self._headers()) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await fn(session)

        return await asyncio.wait_for(_go(), timeout=self.timeout)

    @staticmethod
    def _payload(result) -> dict | list:
        """Extract JSON from an MCP CallToolResult's text content."""
        for block in result.content:
            text = getattr(block, "text", None)
            if text:
                return json.loads(text)
        return {}

    async def _snapshot(self):
        async def fn(session):
            quotes_raw = await session.call_tool(self.tools["quotes"], {
                "symbol": ",".join(self.eligible),
                "convert": self.quote_unit,
            })
            fng_raw = await session.call_tool(self.tools["fear_greed"], {})
            return self._parse_quotes(self._payload(quotes_raw)), self._parse_fng(self._payload(fng_raw))
        return await self._with_session(fn)

    async def _hourly(self, symbols, count):
        async def fn(session):
            out: dict[str, list[float]] = {}
            for sym in symbols:
                raw = await session.call_tool(self.tools["ohlcv"], {
                    "symbol": sym,
                    "convert": self.quote_unit,
                    "interval": "hourly",
                    "count": count,
                })
                out[sym] = self._parse_ohlcv(self._payload(raw))
            return out
        return await self._with_session(fn)

    # ---- validation (fail safe: drop bad data rather than trade on it) --------
    def _validate_quotes(self, snap: dict[str, dict]) -> dict[str, dict]:
        clean: dict[str, dict] = {}
        for sym, q in snap.items():
            price = q.get("price")
            if isinstance(price, (int, float)) and price > 0:
                clean[sym] = q
            else:
                log().warning("dropping %s: bad price %r", sym, price)
        if not clean:
            raise ValueError("no valid quotes returned — refusing to act this cycle")
        return clean

    def _validate_fng(self, fng: float) -> float:
        try:
            v = float(fng)
        except (TypeError, ValueError):
            v = -1
        if not (0 <= v <= 100):
            log().warning("Fear & Greed %r out of range — treating as neutral (50)", fng)
            return 50.0
        return v

    # ---- tolerant parsers (VERIFY-WITH-KEY) -----------------------------------
    def _parse_quotes(self, data) -> dict[str, dict]:
        body = data.get("data", data) if isinstance(data, dict) else {}
        out: dict[str, dict] = {}
        for sym, entry in body.items():
            rec = entry[0] if isinstance(entry, list) else entry
            q = rec.get("quote", {}).get(self.quote_unit, {})
            out[sym] = {
                "price": q.get("price", 0.0),
                "pct_24h": q.get("percent_change_24h", 0.0),
                "pct_7d": q.get("percent_change_7d", 0.0),
            }
        return out

    def _parse_fng(self, data) -> float:
        body = data.get("data", data) if isinstance(data, dict) else data
        if isinstance(body, list) and body:
            body = body[0]
        if isinstance(body, dict):
            return float(body.get("value", body.get("score", 50)))
        return 50.0

    def _parse_ohlcv(self, data) -> list[float]:
        body = data.get("data", data) if isinstance(data, dict) else data
        quotes = body.get("quotes", body) if isinstance(body, dict) else body
        closes: list[float] = []
        for row in quotes or []:
            q = row.get("quote", {}).get(self.quote_unit, row) if isinstance(row, dict) else {}
            c = q.get("close")
            if c is not None:
                closes.append(float(c))
        return closes  # CMC returns oldest->newest

    # ---- mock data (deterministic per token) ----------------------------------
    def _rng(self, token: str) -> random.Random:
        return random.Random(hash((self._seed, token)) & 0xFFFFFFFF)

    def _mock_candles(self, token: str, count: int) -> list[float]:
        rng = self._rng(token)
        price = 1.0 + rng.random() * 100
        out = [price]
        drift = (rng.random() - 0.5) * 0.002
        vol = 0.005 + rng.random() * 0.02
        for _ in range(count - 1):
            price *= 1 + drift + rng.gauss(0, vol)
            out.append(max(price, 1e-6))
        return out

    def _mock_quotes_full(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for sym in self.eligible:
            series = self._mock_candles(sym, 24 * 7 + 1)
            price = series[-1]
            pct_24h = (price / series[-25] - 1) * 100 if len(series) > 25 else 0.0
            pct_7d = (price / series[0] - 1) * 100
            out[sym] = {"price": price, "pct_24h": pct_24h, "pct_7d": pct_7d}
        return out
