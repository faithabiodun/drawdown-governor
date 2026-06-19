"""Test the kill switch + cooldown by forcing a synthetic ~22% drawdown.

Seeds an HWM well above current equity so the next cycle's computed DD crosses the
soft cap, then verifies the engine flattens to stable and enters cooldown.

    python -m scripts.inject_drawdown --mock
"""
import argparse
import time

from agent.loop import build_engine
from agent.obs import setup_logging


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--seed-stable", type=float, default=10000.0)
    args = ap.parse_args()

    setup_logging(logfile=None)
    engine = build_engine(args.config, mock=args.mock, live=False)
    if args.mock:
        # Hold some risk so there is something to flatten, plus stable.
        engine.twak._paper = {engine.stable: 7800.0, "WBNB": 0.0}

    # Run one normal cycle to establish positions + an HWM.
    engine.cycle()

    # Force a 22% drawdown: bump HWM to equity / (1 - 0.22).
    holdings = engine.twak.portfolio()
    prices = engine.cmc.quotes()
    equity = engine._equity(holdings, prices)
    forced_hwm = equity / (1 - 0.221)
    engine.store.set_hwm(forced_hwm)
    print(f"forced HWM={forced_hwm:.2f} vs equity={equity:.2f} -> DD~22.1%")

    # Next cycle should trip the kill switch.
    engine.cycle()
    row = engine.store.recent_cycles(1)[-1]
    cooldown_until = engine.store.get_cooldown_until()

    print(f"governor_k after trip: {row['governor_k']}")
    print(f"cooldown active: {cooldown_until > time.time()} (until {cooldown_until:.0f})")
    holdings_after = engine.twak.portfolio()
    risk_left = {k: v for k, v in holdings_after.items() if k != engine.stable and v > 1e-9}

    assert row["governor_k"] == 0.0, "kill switch did not zero the governor"
    assert cooldown_until > time.time(), "cooldown not set"
    assert not risk_left, f"failed to flatten: {risk_left}"
    print("OK: kill switch flattened to stable and entered cooldown.")


if __name__ == "__main__":
    main()
