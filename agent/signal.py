"""Signal layer: cross-sectional momentum, trend filter, Fear & Greed risk switch.

Boring and robust on purpose. You cannot validate alpha in three days, so the only
job here is to be net positive after costs and to hand direction + conviction to the
deterministic sizing layers. No overfitting.
"""
from __future__ import annotations

from dataclasses import dataclass

from .risk import clip


def zscore(values: list[float]) -> list[float]:
    n = len(values)
    if n == 0:
        return []
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    sd = var ** 0.5
    if sd == 0:
        return [0.0] * n
    return [(v - mean) / sd for v in values]


def ema(prices: list[float], window: int) -> float:
    """Exponential moving average over the given window (newest price last)."""
    if not prices:
        return 0.0
    alpha = 2.0 / (window + 1)
    e = prices[0]
    for p in prices[1:]:
        e = alpha * p + (1 - alpha) * e
    return e


@dataclass
class TokenView:
    symbol: str
    price: float
    ret_24h: float
    ret_7d: float
    prices_hourly: list[float]  # recent hourly closes, newest last


def risk_switch(fng: float, extreme_fear_below: float = 25, extreme_greed_above: float = 80) -> float:
    """Multiplier on sigma_target driven by the Fear & Greed index."""
    if fng < extreme_fear_below:
        return 0.5          # markets gap in fear — halve the budget
    return 1.0              # neutral / greed: normal (N is cut separately under greed)


def top_n(fng: float, base_n: int, extreme_greed_above: float = 80) -> int:
    """Cut breadth under Extreme Greed to dodge blowoff risk."""
    if fng > extreme_greed_above:
        return min(base_n, 3)
    return base_n


def rank_candidates(views: list[TokenView]) -> list[tuple[str, float]]:
    """Rank the whole universe by averaged z-scored 24h/7d return.

    Cheap — needs only the return fields from a single quotes call, no OHLCV.
    Returns (symbol, score) sorted strongest-first.
    """
    if not views:
        return []
    z24 = zscore([v.ret_24h for v in views])
    z7 = zscore([v.ret_7d for v in views])
    scored = [(v.symbol, 0.5 * (a + b)) for v, a, b in zip(views, z24, z7)]
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def trend_filter_select(
    ranked: list[tuple[str, float]],
    prices: dict[str, float],
    hourly: dict[str, list[float]],
    n: int,
    ema_window: int = 24,
    conv_min: float = 0.5,
    conv_max: float = 1.0,
) -> list[tuple[str, float]]:
    """From pre-ranked candidates, keep only those trading above their own short
    EMA, take the top n, and attach conviction. OHLCV (`hourly`) is only needed
    for the candidate pool, not the full universe.
    """
    kept: list[tuple[str, float]] = []
    for sym, score in ranked:
        series = hourly.get(sym)
        if series and prices.get(sym, 0.0) > ema(series, ema_window):
            kept.append((sym, score))
        if len(kept) >= n:
            break
    if not kept:
        return []

    scores = [s for _, s in kept]
    lo, hi = min(scores), max(scores)
    out: list[tuple[str, float]] = []
    for sym, s in kept:
        norm = 1.0 if hi == lo else (s - lo) / (hi - lo)
        out.append((sym, clip(conv_min + norm * (conv_max - conv_min), conv_min, conv_max)))
    return out
