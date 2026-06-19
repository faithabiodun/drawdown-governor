"""End-to-end smoke test against LIVE services, safe by default.

Exercises the real integrations the mock can't: a real CMC MCP call, a real TWAK
wallet read, and a real swap quote. It does NOT trade unless you pass --execute,
and even then only a tiny --usd amount on the configured chain (point config at a
BSC testnet wallet first).

    # read-only: CMC + portfolio + quote, no trade
    python -m scripts.testnet_smoke

    # also execute one tiny round-trip swap (testnet!) to prove signing works
    python -m scripts.testnet_smoke --execute --usd 1 --token CAKE

This is the bridge between "passes offline tests" and "safe to run live". Run it on
the VPS with real keys before the window; confirm the VERIFY-WITH-KEY field paths in
data.py / execution.py against what you see here.
"""
from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

from agent.config import load_config
from agent.data import CmcClient
from agent.execution import SwapError, Twak
from agent.obs import setup_logging, log


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--token", default="CAKE", help="token to quote/trade against the stable")
    ap.add_argument("--usd", type=float, default=1.0, help="tiny notional for the quote/swap")
    ap.add_argument("--execute", action="store_true", help="actually send a swap (testnet!)")
    args = ap.parse_args()

    load_dotenv()
    setup_logging(logfile=None)
    cfg = load_config(args.config, live=False)
    stable = cfg["execution"]["stable"]

    # 1. CMC MCP — real quotes + Fear & Greed.
    cmc = CmcClient(eligible=[args.token, stable], mock=False,
                    url=cfg["cmc"]["url"], quote_unit=cfg["cmc"]["quote_unit"], tools=cfg["cmc"]["tools"])
    snap, fng = cmc.market_snapshot()
    print(f"[CMC] {args.token} price={snap.get(args.token, {}).get('price')}  F&G={fng}")
    hourly = cmc.hourly_for([args.token], cfg["vol_target"]["seed_candles"])
    print(f"[CMC] {args.token} hourly candles: {len(hourly.get(args.token, []))}")

    # 2. TWAK — real wallet read.
    twak = Twak(stable=stable, chain=cfg["execution"]["chain"],
                slippage_pct=cfg["execution"]["slippage_pct"], mock=False)
    holdings = twak.portfolio()
    print(f"[TWAK] portfolio balances: { {k: round(v, 6) for k, v in holdings.items()} }")

    # 3. TWAK — real swap QUOTE (no execution).
    q = twak.quote(args.usd, stable, args.token)
    print(f"[TWAK] quote {args.usd} {stable}->{args.token}: "
          f"fee={q['fee']:.4%} impact={q['price_impact']:.4%}")

    # 4. Optional: execute one tiny swap to prove the agent can sign + submit.
    if args.execute:
        if holdings.get(stable, 0.0) < args.usd:
            print(f"[SWAP] skipped: need >= {args.usd} {stable}, have {holdings.get(stable, 0)}")
            return 1
        print(f"[SWAP] executing {args.usd} {stable} -> {args.token} (testnet) ...")
        try:
            res = twak.swap(args.usd, stable, args.token)
            print(f"[SWAP] OK tx={res['tx_hash']} received={res.get('received')}")
        except SwapError as e:
            print(f"[SWAP] FAILED: {e}")
            return 1
    else:
        print("[SWAP] skipped (read-only). Pass --execute to send a tiny testnet swap.")

    print("\nSmoke test complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
