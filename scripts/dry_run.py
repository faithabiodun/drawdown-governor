"""48h dry run: live data path with execution mocked (paper portfolio).

Confirms the governor curve, trade-count pacing, and that there is no path to 30%.
Run with mock=True to use deterministic synthetic data and no network:

    python -m scripts.dry_run --cycles 96 --mock

Each cycle == 30 min, so 96 cycles == 48h.
"""
import argparse

from agent.loop import build_engine
from agent.obs import setup_logging


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--cycles", type=int, default=96)
    ap.add_argument("--mock", action="store_true", help="use synthetic data, no network")
    ap.add_argument("--seed-stable", type=float, default=10000.0,
                    help="starting stable balance for the paper portfolio (mock only)")
    args = ap.parse_args()

    setup_logging(logfile=None)
    engine = build_engine(args.config, mock=args.mock, live=False)
    if args.mock:
        engine.twak._paper = {engine.stable: args.seed_stable}

    print(f"{'cycle':>5}  {'equity':>12}  {'hwm':>12}  {'dd%':>6}  {'gov_k':>6}  {'trades':>6}")
    for i in range(args.cycles):
        engine.cycle()
        row = engine.store.recent_cycles(1)[-1]
        print(f"{i:>5}  {row['equity']:>12.2f}  {row['hwm']:>12.2f}  "
              f"{row['dd']*100:>6.2f}  {row['governor_k']:>6.3f}  {row['trade_count']:>6}")

    cycles = engine.store.recent_cycles(args.cycles)
    max_dd = max(c["dd"] for c in cycles)
    print("\n--- summary ---")
    print(f"max drawdown reached: {max_dd*100:.2f}%   (hard gate 30%, soft cap 22%)")
    print(f"final trade count:    {engine.store.get_trade_count()}")
    assert max_dd < 0.30, "PATH TO DISQUALIFICATION — investigate before going live"
    print("OK: never reached the hard gate.")


if __name__ == "__main__":
    main()
