"""Read-only FastAPI monitor. Live equity, HWM, drawdown vs soft/hard caps,
governor multiplier, open positions, trade log. This is also the demo.

    uvicorn dashboard.server:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

import os

import yaml
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from agent.state import Store

CONFIG_PATH = os.getenv("DG_CONFIG", "config.yaml")
with open(CONFIG_PATH) as f:
    CFG = yaml.safe_load(f)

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
    return JSONResponse({
        "caps": {"d_soft": CFG["risk"]["d_soft"], "d_hard": CFG["risk"]["d_hard"]},
        "latest": latest,
        "hwm": store.get_hwm(),
        "trade_count": store.get_trade_count(),
        "min_trade_count": CFG["contest"].get("min_trade_count", 0),
        "cooldown_until": store.get_cooldown_until(),
        "cycles": cycles,
        "trades": store.recent_trades(100),
        "entries": store.get_entries(),
    })
