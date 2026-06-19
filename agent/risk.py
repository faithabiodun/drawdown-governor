"""Deterministic risk engine: EWMA vol, vol targeting, the drawdown governor, stops.

This is the edge. Everything here is pure and fully testable offline — no network,
no clock surprises. The signal can be mediocre; this layer is what keeps the agent
from ever touching the 30% disqualification gate.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def log_returns(prices: list[float]) -> list[float]:
    """Hourly log returns from a price series (oldest -> newest)."""
    out: list[float] = []
    for prev, cur in zip(prices, prices[1:]):
        if prev > 0 and cur > 0:
            out.append(math.log(cur / prev))
    return out


def ewma_vol(prices: list[float], lam: float = 0.94, floor: float = 0.002) -> float:
    """EWMA hourly volatility seeded from a price series.

    var_t = lam * var_{t-1} + (1 - lam) * r_t^2
    Returns sqrt(var) with a floor so a flatlining pair cannot blow up position size.
    """
    rets = log_returns(prices)
    if not rets:
        return floor
    # Seed variance with the sample variance of the seed window, then roll forward.
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    for r in rets:
        var = lam * var + (1 - lam) * (r * r)
    return max(math.sqrt(var), floor)


def vol_target_fraction(
    sigma_token: float,
    sigma_target: float,
    max_per_token: float = 0.20,
    sigma_floor: float = 0.002,
) -> float:
    """Fraction of equity for one token so each contributes equal risk."""
    sigma_token = max(sigma_token, sigma_floor)
    return clip(sigma_target / sigma_token, 0.0, max_per_token)


@dataclass
class GovernorState:
    hwm: float | None = None


def update_hwm(hwm: float | None, equity: float) -> float:
    return equity if hwm is None else max(hwm, equity)


def drawdown(hwm: float, equity: float) -> float:
    """Current drawdown in [0, 1]. Zero if equity is at or above the high-water mark."""
    if hwm <= 0:
        return 0.0
    return max(0.0, (hwm - equity) / hwm)


def governor_k(dd: float, d_soft: float = 0.22, p: float = 1.5) -> float:
    """Convex governor multiplier: ~full size while the buffer is healthy, then
    cuts hard near the soft cap. Returns 0 at or beyond the soft cap (kill switch)."""
    budget_left = clip((d_soft - dd) / d_soft, 0.0, 1.0)
    return budget_left ** p


def kill_switch_tripped(dd: float, d_soft: float = 0.22) -> bool:
    return dd >= d_soft


def normalize_gross(targets: dict[str, float], gross_max: float = 1.0) -> dict[str, float]:
    """Scale weights down (never up) so gross exposure does not exceed gross_max."""
    gross = sum(abs(w) for w in targets.values())
    if gross <= gross_max or gross == 0:
        return dict(targets)
    scale = gross_max / gross
    return {t: w * scale for t, w in targets.items()}


def stop_hit(entry_price: float, mark_price: float, stop: float = 0.08) -> bool:
    """True if a long position is down more than `stop` from entry."""
    if entry_price <= 0:
        return False
    return (mark_price - entry_price) / entry_price <= -stop


def position_weight(
    direction: float,
    vtf: float,
    gov_k: float,
    conviction: float,
) -> float:
    """weight = direction * vol_target_fraction * governor_k * conviction"""
    return direction * vtf * gov_k * conviction
