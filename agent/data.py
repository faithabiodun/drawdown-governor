"""CMC AI Agent Hub (MCP) client: quotes, 1h OHLCV, Fear & Greed, trending.

TODO(live-docs): wire the actual CMC MCP server. The exact tool/method names and
auth flow must be confirmed against the live CMC AI Agent Hub docs before the window.
This module defines the interface the rest of the engine depends on, plus a
deterministic mock so scripts/dry_run.py and the tests run without network.
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass

from .signal import TokenView


@dataclass
class CmcClient:
    """Thin wrapper over the CMC MCP server.

    Replace the method bodies with real MCP calls. Keep the signatures stable —
    loop.py and signal.py are written against them.
    """
    eligible: list[str]
    mock: bool = False
    _seed: int = 7

    # ---- public interface -----------------------------------------------------
    def quotes(self) -> dict[str, float]:
        """Latest spot price per eligible token."""
        if self.mock:
            return self._mock_quotes()
        raise NotImplementedError("Wire CMC MCP `quotes` here (confirm tool name in live docs).")

    def hourly_candles(self, token: str, count: int = 48) -> list[float]:
        """Recent hourly closes (oldest -> newest), length up to `count`."""
        if self.mock:
            return self._mock_candles(token, count)
        raise NotImplementedError("Wire CMC MCP 1h OHLCV here.")

    def fear_greed(self) -> float:
        """CMC Fear & Greed index, 0..100."""
        if self.mock:
            return float(os.getenv("MOCK_FNG", "55"))
        raise NotImplementedError("Wire CMC MCP Fear & Greed here.")

    def token_views(self) -> list[TokenView]:
        """Assemble per-token views (price + 24h/7d return + hourly series) for the signal."""
        prices = self.quotes()
        views: list[TokenView] = []
        for sym in self.eligible:
            if sym not in prices:
                continue
            hourly = self.hourly_candles(sym, 48 * 7)  # ~7d of hourly for the 7d return
            ret_24h = self._ret(hourly, 24)
            ret_7d = self._ret(hourly, 24 * 7)
            views.append(
                TokenView(
                    symbol=sym,
                    price=prices[sym],
                    ret_24h=ret_24h,
                    ret_7d=ret_7d,
                    prices_hourly=hourly,
                )
            )
        return views

    # ---- helpers --------------------------------------------------------------
    @staticmethod
    def _ret(series: list[float], lookback: int) -> float:
        if len(series) <= lookback or series[-1 - lookback] <= 0:
            return 0.0
        return series[-1] / series[-1 - lookback] - 1.0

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

    def _mock_quotes(self) -> dict[str, float]:
        return {sym: self._mock_candles(sym, 2)[-1] for sym in self.eligible}
