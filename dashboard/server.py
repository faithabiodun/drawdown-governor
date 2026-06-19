"""Read-only API + static host for the Drawdown Governor monitor.

On the VPS this serves both the API (/api/*) and the website (web/). The same
website is also deployable as a static site to Vercel, pointed at this API's public
URL via CORS — see web/README. The API is strictly read-only: the agent is
set-and-watch by design; nothing here can steer it.

    uvicorn dashboard.server:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

import os
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from agent.config import load_config
from agent.state import Store

CONFIG_PATH = os.getenv("DG_CONFIG", "config.yaml")
CFG = load_config(CONFIG_PATH, live=False)  # read-only monitor: don't enforce 149 rule
store = Store(CFG["infra"]["db_path"])

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "web")

app = FastAPI(title="Drawdown Governor")

# Allow the Vercel-hosted static site (or any monitor) to read the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("DG_CORS_ORIGINS", "*").split(","),
    allow_methods=["GET"],
    allow_headers=["*"],
)


def _meta() -> dict:
    return {
        "caps": {"d_soft": CFG["risk"]["d_soft"], "d_hard": CFG["risk"]["d_hard"]},
        "governor_p": CFG["risk"]["governor_p"],
        "per_trade_stop": CFG["risk"]["per_trade_stop"],
        "interval_minutes": CFG["execution"]["loop_interval_minutes"],
        "stable": CFG["execution"]["stable"],
        "chain": CFG["execution"]["chain"],
        "universe_size": len(CFG["universe"]),
        "min_trade_count": CFG["contest"].get("min_trade_count", 0),
        "registry_contract": CFG["contest"].get("registry_contract"),
        "window_start": CFG["contest"].get("window_start_utc"),
        "window_end": CFG["contest"].get("window_end_utc"),
    }


@app.get("/api/state")
def state():
    cycles = store.recent_cycles(500)
    latest = cycles[-1] if cycles else None
    interval = CFG["execution"]["loop_interval_minutes"] * 60
    age = (time.time() - latest["ts"]) if latest else None
    stale = age is not None and age > 2 * interval
    return JSONResponse({
        "meta": _meta(),
        "latest": latest,
        "hwm": store.get_hwm(),
        "trade_count": store.get_trade_count(),
        "min_trade_count": CFG["contest"].get("min_trade_count", 0),
        "cooldown_until": store.get_cooldown_until(),
        "fng": store.get_fng(),
        "last_cycle_age_seconds": age,
        "stale": stale,
        "cycles": cycles,
        "trades": store.recent_trades(100),
        "positions": store.get_positions(),
        "entries": store.get_entries(),
        "server_time": time.time(),
    })


@app.get("/healthz")
def healthz():
    cycles = store.recent_cycles(1)
    if not cycles:
        return JSONResponse({"ok": False, "reason": "no cycles yet"}, status_code=503)
    interval = CFG["execution"]["loop_interval_minutes"] * 60
    age = time.time() - cycles[-1]["ts"]
    ok = age <= 2 * interval
    return JSONResponse({"ok": ok, "age_seconds": age}, status_code=200 if ok else 503)


# Serve the website at root (index.html, app.js, styles.css). API routes above are
# registered first, so they take precedence over this catch-all static mount.
if os.path.isdir(WEB):
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
