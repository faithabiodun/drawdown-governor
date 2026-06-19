"""Go/no-go preflight. Run on the VPS before the window opens. Every check must
pass before the agent is allowed to trade live.

    python -m scripts.preflight

Exits non-zero on any failure so it can gate a systemd ExecStartPre or a deploy step.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from dotenv import load_dotenv

from agent.config import load_config, ConfigError

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))


def main() -> int:
    load_dotenv()

    # 1. Config valid for live (enforces 149-token universe, sane caps).
    try:
        cfg = load_config("config.yaml", live=True)
        check("config valid (live)", True)
    except ConfigError as e:
        check("config valid (live)", False, str(e))
        cfg = None

    # 2. Secrets present.
    for var in ("CMC_MCP_API_KEY", "PRIVATE_KEY", "WALLET_PASSWORD", "TWAK_WALLET_PASSWORD"):
        check(f"env {var} set", bool(os.getenv(var)))

    # 3. TWAK CLI installed.
    check("twak CLI on PATH", shutil.which("twak") is not None,
          "install: npm i -g @trustwallet/cli")

    # 4. CMC MCP reachable + parses (uses a tiny sample to conserve credits).
    if cfg:
        try:
            from agent.data import CmcClient
            sample = [s for s in cfg["universe"] if s != cfg["execution"]["stable"]][:2]
            cmc = CmcClient(eligible=sample, mock=False, url=cfg["cmc"]["url"],
                            quote_unit=cfg["cmc"]["quote_unit"], tools=cfg["cmc"]["tools"])
            snap, fng = cmc.market_snapshot()
            check("CMC MCP quotes + F&G", bool(snap) and 0 <= fng <= 100,
                  f"{len(snap)} quotes, fng={fng}")
        except Exception as e:  # noqa: BLE001
            check("CMC MCP quotes + F&G", False, str(e))

    # 5. TWAK wallet reachable (read-only portfolio call).
    if cfg and shutil.which("twak"):
        try:
            from agent.execution import Twak
            twak = Twak(stable=cfg["execution"]["stable"], chain=cfg["execution"]["chain"])
            holdings = twak.portfolio()
            check("TWAK wallet portfolio", True, f"{len(holdings)} balances")
        except Exception as e:  # noqa: BLE001
            check("TWAK wallet portfolio", False, str(e))

    # 6. On-chain registration verified (manual confirmation hook).
    check("agent wallet registered on-chain", os.getenv("DG_REGISTERED") == "1",
          "set DG_REGISTERED=1 after verifying the registration tx on bsctrace")

    # report
    print("\nPreflight:")
    failed = 0
    for name, ok, detail in CHECKS:
        mark = "PASS" if ok else "FAIL"
        line = f"  [{mark}] {name}"
        if detail:
            line += f"  ({detail})"
        print(line)
        failed += not ok

    print()
    if failed:
        print(f"NOT READY: {failed} check(s) failed.")
        return 1
    print("READY: all checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
