"""Config loading with fail-fast validation.

A live trading agent must never start on a malformed config — a wrong sign or a
swapped soft/hard cap is how you breach the gate. `load_config` collects every
problem and refuses to start if any exist.
"""
from __future__ import annotations

import re

import yaml

_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")


class ConfigError(ValueError):
    pass


def _req(d: dict, path: str, errs: list[str]):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            errs.append(f"missing required key: {path}")
            return None
        cur = cur[part]
    return cur


def _between(val, lo, hi, name, errs, inclusive_hi=True):
    try:
        v = float(val)
    except (TypeError, ValueError):
        errs.append(f"{name}: not a number ({val!r})")
        return
    ok = lo <= v <= hi if inclusive_hi else lo <= v < hi
    if not ok:
        errs.append(f"{name}: {v} out of range [{lo}, {hi}]")


def validate(cfg: dict, live: bool = True) -> list[str]:
    errs: list[str] = []
    for key in ("contest", "risk", "vol_target", "signal", "fear_greed",
                "execution", "cmc", "infra", "universe"):
        if key not in cfg:
            errs.append(f"missing top-level section: {key}")
    if errs:
        return errs

    # contest
    addr = _req(cfg, "contest.registry_contract", errs)
    if addr and not _ADDR.match(str(addr)):
        errs.append(f"contest.registry_contract is not a valid address: {addr}")

    # risk: soft strictly below hard, both sane
    r = cfg["risk"]
    _between(r.get("d_soft"), 0.01, 0.99, "risk.d_soft", errs)
    _between(r.get("d_hard"), 0.01, 0.99, "risk.d_hard", errs)
    if "d_soft" in r and "d_hard" in r and float(r["d_soft"]) >= float(r["d_hard"]):
        errs.append(f"risk.d_soft ({r['d_soft']}) must be strictly below risk.d_hard ({r['d_hard']})")
    _between(r.get("governor_p"), 0.1, 10, "risk.governor_p", errs)
    _between(r.get("cooldown_hours"), 0, 168, "risk.cooldown_hours", errs)
    _between(r.get("per_trade_stop"), 0.001, 0.99, "risk.per_trade_stop", errs)

    # vol_target
    vt = cfg["vol_target"]
    _between(vt.get("base_sigma"), 1e-5, 1.0, "vol_target.base_sigma", errs)
    _between(vt.get("ewma_lambda"), 0.5, 0.999, "vol_target.ewma_lambda", errs)
    _between(vt.get("seed_candles"), 25, 1000, "vol_target.seed_candles", errs)
    _between(vt.get("sigma_floor"), 1e-6, 0.1, "vol_target.sigma_floor", errs)
    _between(vt.get("max_per_token"), 0.01, 1.0, "vol_target.max_per_token", errs)
    _between(vt.get("gross_max"), 0.1, 5.0, "vol_target.gross_max", errs)

    # signal
    s = cfg["signal"]
    _between(s.get("top_n"), 1, 50, "signal.top_n", errs)
    _between(s.get("ema_window_hours"), 2, 720, "signal.ema_window_hours", errs)
    _between(s.get("conviction_min"), 0.0, 1.0, "signal.conviction_min", errs)
    _between(s.get("conviction_max"), 0.0, 1.0, "signal.conviction_max", errs)
    if "conviction_min" in s and "conviction_max" in s and s["conviction_min"] > s["conviction_max"]:
        errs.append("signal.conviction_min must be <= signal.conviction_max")

    # execution
    e = cfg["execution"]
    for k in ("stable", "chain"):
        if not e.get(k):
            errs.append(f"execution.{k} must be set")
    _between(e.get("rebalance_band"), 0.0, 1.0, "execution.rebalance_band", errs)
    _between(e.get("loop_interval_minutes"), 1, 1440, "execution.loop_interval_minutes", errs)
    _between(e.get("slippage_pct"), 0.0, 50.0, "execution.slippage_pct", errs)

    # cmc
    c = cfg["cmc"]
    if not c.get("url"):
        errs.append("cmc.url must be set")
    for t in ("quotes", "ohlcv", "fear_greed"):
        if not c.get("tools", {}).get(t):
            errs.append(f"cmc.tools.{t} must be set")
    _between(c.get("candidate_pool", 15), 1, 149, "cmc.candidate_pool", errs)

    # universe
    u = cfg["universe"]
    if not isinstance(u, list) or len(u) < 2:
        errs.append("universe must be a list of at least 2 tokens")
    elif e.get("stable") and e["stable"] not in u:
        errs.append(f"universe must include the stable token {e.get('stable')!r}")
    if live and isinstance(u, list) and len(u) != 149:
        errs.append(f"universe has {len(u)} tokens; the contest universe is 149 "
                    "(set live=False to bypass during the dry run)")
    if isinstance(u, list) and len(u) != len(set(u)):
        errs.append("universe contains duplicate symbols")

    return errs


def load_config(path: str = "config.yaml", live: bool = True) -> dict:
    with open(path) as f:
        cfg = yaml.safe_load(f)
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path} did not parse to a mapping")
    errs = validate(cfg, live=live)
    if errs:
        raise ConfigError("invalid config:\n  - " + "\n  - ".join(errs))
    return cfg
