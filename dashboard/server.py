"""Read-only FastAPI monitor. Live equity, HWM, drawdown vs soft/hard caps,
governor multiplier, open positions, trade log. This is also the demo.

    uvicorn dashboard.server:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

import os
import time

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from agent.config import load_config
from agent.state import Store

CONFIG_PATH = os.getenv("DG_CONFIG", "config.yaml")
# Read-only monitor: don't enforce the 149-token live rule here.
CFG = load_config(CONFIG_PATH, live=False)

store = Store(CFG["infra"]["db_path"])
app = FastAPI(title="Drawdown Governor")

HERE = os.path.dirname(__file__)


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "index.html"))


@app.get("/api/state")
def state():
    cycles = store.recent_cycles(500)
    latest = cycles[-1] if cycles else None
    interval = CFG["execution"]["loop_interval_minutes"] * 60
    age = (time.time() - latest["ts"]) if latest else None
    # Stale if we've missed more than ~2 intervals since the last logged cycle.
    stale = age is not None and age > 2 * interval
    return JSONResponse({
        "caps": {"d_soft": CFG["risk"]["d_soft"], "d_hard": CFG["risk"]["d_hard"]},
        "latest": latest,
        "hwm": store.get_hwm(),
        "trade_count": store.get_trade_count(),
        "min_trade_count": CFG["contest"].get("min_trade_count", 0),
        "cooldown_until": store.get_cooldown_until(),
        "last_cycle_age_seconds": age,
        "stale": stale,
        "cycles": cycles,
        "trades": store.recent_trades(100),
        "entries": store.get_entries(),
    })


@app.get("/healthz")
def healthz():
    """Liveness probe: 200 only if a cycle was logged recently."""
    cycles = store.recent_cycles(1)
    if not cycles:
        return JSONResponse({"ok": False, "reason": "no cycles yet"}, status_code=503)
    interval = CFG["execution"]["loop_interval_minutes"] * 60
    age = time.time() - cycles[-1]["ts"]
    ok = age <= 2 * interval
    return JSONResponse({"ok": ok, "age_seconds": age}, status_code=200 if ok else 503)
