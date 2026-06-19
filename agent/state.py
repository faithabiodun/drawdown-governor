"""SQLite persistence. Survives restarts so a crash never resets the HWM or the
trade count and never loses track of entry prices. State of record for the dashboard.

On restart, equity and holdings are rebuilt from TWAK (on-chain truth); only the
HWM, entry prices, trade count, and cycle telemetry live here.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS entries (
    token       TEXT PRIMARY KEY,
    entry_price REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cycles (
    ts          REAL NOT NULL,
    equity      REAL NOT NULL,
    hwm         REAL NOT NULL,
    dd          REAL NOT NULL,
    governor_k  REAL NOT NULL,
    trade_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    ts        REAL NOT NULL,
    token     TEXT NOT NULL,
    side      TEXT NOT NULL,
    amount    REAL NOT NULL,
    price     REAL NOT NULL,
    tx_hash   TEXT
);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)
            c.commit()

    def _conn(self) -> sqlite3.Connection:
        # WAL lets the read-only dashboard query while the loop writes; busy_timeout
        # avoids "database is locked" if they collide. timeout covers the connect.
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    # --- meta (HWM, trade_count, cooldown_until) -------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with closing(self._conn()) as c:
            row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            c.commit()

    def get_hwm(self) -> float | None:
        v = self.get_meta("hwm")
        return float(v) if v is not None else None

    def set_hwm(self, hwm: float) -> None:
        self.set_meta("hwm", repr(hwm))

    def get_trade_count(self) -> int:
        return int(self.get_meta("trade_count", "0"))

    def set_trade_count(self, n: int) -> None:
        self.set_meta("trade_count", str(n))

    def get_cooldown_until(self) -> float:
        return float(self.get_meta("cooldown_until", "0"))

    def set_cooldown_until(self, ts: float) -> None:
        self.set_meta("cooldown_until", repr(ts))

    def set_positions(self, positions: list[dict]) -> None:
        """Latest open-position snapshot (token, qty, price, value, weight, entry,
        pnl_pct) for the dashboard. Replaced wholesale each cycle."""
        self.set_meta("positions", json.dumps(positions))

    def get_positions(self) -> list[dict]:
        raw = self.get_meta("positions")
        return json.loads(raw) if raw else []

    def set_fng(self, fng: float) -> None:
        self.set_meta("fng", repr(fng))

    def get_fng(self) -> float | None:
        v = self.get_meta("fng")
        return float(v) if v is not None else None

    # --- entry prices ----------------------------------------------------------
    def set_entry(self, token: str, price: float) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO entries(token,entry_price,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(token) DO UPDATE SET entry_price=excluded.entry_price, "
                "updated_at=excluded.updated_at",
                (token, price, time.time()),
            )
            c.commit()

    def clear_entry(self, token: str) -> None:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM entries WHERE token=?", (token,))
            c.commit()

    def get_entries(self) -> dict[str, float]:
        with closing(self._conn()) as c:
            rows = c.execute("SELECT token, entry_price FROM entries").fetchall()
            return {r["token"]: r["entry_price"] for r in rows}

    # --- telemetry -------------------------------------------------------------
    def log_cycle(self, equity, hwm, dd, governor_k, trade_count) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO cycles(ts,equity,hwm,dd,governor_k,trade_count) "
                "VALUES(?,?,?,?,?,?)",
                (time.time(), equity, hwm, dd, governor_k, trade_count),
            )
            c.commit()

    def log_trade(self, token, side, amount, price, tx_hash=None) -> None:
        with closing(self._conn()) as c:
            c.execute(
                "INSERT INTO trades(ts,token,side,amount,price,tx_hash) VALUES(?,?,?,?,?,?)",
                (time.time(), token, side, amount, price, tx_hash),
            )
            c.commit()

    def recent_cycles(self, limit: int = 500) -> list[dict]:
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT * FROM cycles ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def recent_trades(self, limit: int = 100) -> list[dict]:
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT * FROM trades ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
