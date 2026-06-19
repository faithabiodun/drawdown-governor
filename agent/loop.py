"""Scheduler + cycle orchestration. The 30-minute decision loop.

Order each cycle: read truth from chain -> validate -> governor -> signal -> size ->
cost-gated rebalance -> per-trade stops -> log. Deterministic downstream of the signal.

Production safety model:
- A failure in any cycle is logged and swallowed; the scheduler keeps firing. A
  missed cycle is survivable; a crashed process near the cap is not.
- If the portfolio can't be fully and safely valued (a held token has no price), the
  cycle SKIPS — it does not trade and does not flatten. Acting on mis-valued equity is
  how you breach the cap from either direction.
- The trade count and entry prices advance only after a swap actually confirms.
- Each rebalance leg is isolated: one failed swap doesn't abort the rest of the cycle.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from apscheduler.schedulers.blocking import BlockingScheduler

from . import risk, signal
from .config import load_config
from .data import CmcClient
from .execution import SwapError, Twak
from .obs import log, setup_logging
from .state import Store


@dataclass
class Engine:
    cfg: dict
    cmc: CmcClient
    twak: Twak
    store: Store

    # ---- config shortcuts -----------------------------------------------------
    @property
    def stable(self) -> str:
        return self.cfg["execution"]["stable"]

    @property
    def d_soft(self) -> float:
        return self.cfg["risk"]["d_soft"]

    # ---- scheduler entry point (never raises) ---------------------------------
    def cycle_safe(self) -> None:
        try:
            self.cycle()
        except Exception:  # noqa: BLE001 — last line of defense; keep the loop alive
            log().exception("cycle failed — skipping this interval, loop continues")

    # ---- one cycle ------------------------------------------------------------
    def cycle(self) -> None:
        c = self.cfg
        snapshot, fng = self.cmc.market_snapshot()   # validated; raises if unusable
        prices = {s: q["price"] for s, q in snapshot.items()}
        holdings = self.twak.portfolio()             # on-chain truth
        self._reconcile_entries(holdings)

        # FAIL-SAFE: refuse to act if any held position can't be priced.
        unpriced = [t for t, q in holdings.items()
                    if t != self.stable and q > 0 and prices.get(t, 0.0) <= 0]
        if unpriced:
            log().error("held tokens unpriced %s — skipping cycle (no trade, no flatten)", unpriced)
            return

        equity = self._equity(holdings, prices)
        if equity <= 0:
            log().error("non-positive equity %.4f — skipping cycle", equity)
            return
        hwm = risk.update_hwm(self.store.get_hwm(), equity)
        self.store.set_hwm(hwm)
        dd = risk.drawdown(hwm, equity)
        now = time.time()

        # --- cooldown gate ---
        if now < self.store.get_cooldown_until():
            log().info("cooldown active; equity=%.2f dd=%.3f", equity, dd)
            self._log(equity, hwm, dd, 0.0)
            return

        # --- governor / kill switch ---
        if risk.kill_switch_tripped(dd, self.d_soft):
            log().warning("KILL SWITCH dd=%.3f >= d_soft=%.3f — flattening to %s",
                          dd, self.d_soft, self.stable)
            self._flatten_to_stable(holdings, prices)
            self.store.set_cooldown_until(now + c["risk"]["cooldown_hours"] * 3600)
            self._log(equity, hwm, dd, 0.0)
            return
        gov_k = risk.governor_k(dd, self.d_soft, c["risk"]["governor_p"])

        # --- signal: rank cheaply on quotes, then pull OHLCV only for candidates ---
        fg = c["fear_greed"]
        sigma_target = c["vol_target"]["base_sigma"] * signal.risk_switch(
            fng, fg["extreme_fear_below"], fg["extreme_greed_above"]
        )
        n = signal.top_n(fng, c["signal"]["top_n"], fg["extreme_greed_above"])
        views = self.cmc.token_views(snapshot)
        ranked = signal.rank_candidates(views)
        pool = [sym for sym, _ in ranked[: c["cmc"]["candidate_pool"]]]
        vt = c["vol_target"]
        hourly = self.cmc.hourly_for(pool, vt["seed_candles"])
        longs = signal.trend_filter_select(
            ranked, prices, hourly, n,
            ema_window=c["signal"]["ema_window_hours"],
            conv_min=c["signal"]["conviction_min"],
            conv_max=c["signal"]["conviction_max"],
        )

        # --- size (reuse the OHLCV already pulled for the pool) ---
        targets: dict[str, float] = {}
        for sym, conv in longs:
            sigma_tok = risk.ewma_vol(hourly.get(sym, []), vt["ewma_lambda"], vt["sigma_floor"])
            vtf = risk.vol_target_fraction(sigma_tok, sigma_target, vt["max_per_token"], vt["sigma_floor"])
            targets[sym] = risk.position_weight(1.0, vtf, gov_k, conv)
        targets = risk.normalize_gross(targets, vt["gross_max"])

        # --- cost-gated rebalance (each leg isolated) ---
        band = self._rebalance_band(now)
        tc = self.store.get_trade_count()
        for sym in self.cmc.eligible:
            if sym == self.stable:
                continue
            cur = self._weight(sym, holdings, equity, prices)
            tgt = targets.get(sym, 0.0)
            delta = tgt - cur
            if abs(delta) <= band:
                continue
            try:
                if self._edge_beats_cost(sym, delta, equity) and self._rebalance(sym, delta, tgt, equity, prices):
                    tc += 1
            except (SwapError, RuntimeError) as e:
                log().error("rebalance %s skipped: %s", sym, e)
        self.store.set_trade_count(tc)

        # --- per-trade stops ---
        self._enforce_stops(holdings, prices, c["risk"]["per_trade_stop"])

        # refresh holdings post-trade for an accurate snapshot
        self._snapshot_positions(self.twak.portfolio(), prices)
        self.store.set_fng(fng)
        log().info("cycle ok equity=%.2f hwm=%.2f dd=%.3f gov_k=%.3f trades=%d longs=%d",
                   equity, hwm, dd, gov_k, tc, len(longs))
        self._log(equity, hwm, dd, gov_k)

    # ---- startup --------------------------------------------------------------
    def reconcile_startup(self) -> None:
        """Rebuild a coherent view from chain + SQLite after a (re)start."""
        holdings = self.twak.portfolio()
        snapshot, _ = self.cmc.market_snapshot()
        prices = {s: q["price"] for s, q in snapshot.items()}
        equity = self._equity(holdings, prices)
        hwm = self.store.get_hwm()
        self._reconcile_entries(holdings)
        log().info("startup reconcile: equity=%.2f stored_hwm=%s trade_count=%d positions=%s",
                   equity, f"{hwm:.2f}" if hwm else "none", self.store.get_trade_count(),
                   {t: q for t, q in holdings.items() if t != self.stable and q > 0})

    def _reconcile_entries(self, holdings: dict) -> None:
        """Drop entry rows for tokens no longer held (manual sells, prior full exits)."""
        for sym in list(self.store.get_entries()):
            if holdings.get(sym, 0.0) <= 0:
                self.store.clear_entry(sym)

    # ---- helpers --------------------------------------------------------------
    def _equity(self, holdings: dict, prices: dict) -> float:
        total = holdings.get(self.stable, 0.0)
        for t, qty in holdings.items():
            if t == self.stable:
                continue
            total += qty * prices.get(t, 0.0)
        return total

    def _weight(self, sym, holdings, equity, prices) -> float:
        if equity <= 0:
            return 0.0
        return holdings.get(sym, 0.0) * prices.get(sym, 0.0) / equity

    def _rebalance_band(self, now: float) -> float:
        """Relax the band late in the window if behind on the enforced trade count."""
        ex = self.cfg["execution"]
        min_tc = self.cfg["contest"].get("min_trade_count", 0)
        if min_tc and self.store.get_trade_count() < min_tc:
            if now > self._back_third_start():
                log().info("behind on trade count (%d/%d) in back third — relaxing band",
                           self.store.get_trade_count(), min_tc)
                return ex["rebalance_band_relaxed"]
        return ex["rebalance_band"]

    def _back_third_start(self) -> float:
        c = self.cfg["contest"]
        s = datetime.fromisoformat(c["window_start_utc"].replace("Z", "+00:00")).timestamp()
        e = datetime.fromisoformat(c["window_end_utc"].replace("Z", "+00:00")).timestamp()
        return s + (e - s) * (2 / 3)

    def _edge_beats_cost(self, sym, delta, equity) -> bool:
        notional = abs(delta) * equity
        if notional <= 0:
            return False
        q = self.twak.quote(notional, self.stable, sym)
        cost = q.get("fee", 0.0) + q.get("price_impact", 0.0)
        return abs(delta) > cost

    def _rebalance(self, sym, delta, tgt, equity, prices) -> bool:
        """Execute one rebalance leg. Returns True iff a swap confirmed."""
        notional = abs(delta) * equity
        price = prices.get(sym, 0.0)
        if price <= 0:
            return False
        if delta > 0:
            res = self.twak.swap(notional, self.stable, sym)   # buy: amount in stable units
            self.store.set_entry(sym, price)
            self.store.log_trade(sym, "buy", notional, price, res.get("tx_hash"))
        else:
            qty = notional / price
            res = self.twak.swap(qty, sym, self.stable)         # sell: amount in token units
            self.store.log_trade(sym, "sell", notional, price, res.get("tx_hash"))
            if tgt <= 1e-9:
                self.store.clear_entry(sym)
        return True

    def _enforce_stops(self, holdings, prices, stop) -> None:
        for sym, entry in self.store.get_entries().items():
            mark = prices.get(sym, 0.0)
            qty = holdings.get(sym, 0.0)
            if qty > 0 and mark > 0 and risk.stop_hit(entry, mark, stop):
                try:
                    res = self.twak.swap(qty, sym, self.stable)
                except (SwapError, RuntimeError) as e:
                    log().error("stop-out %s FAILED (position still open): %s", sym, e)
                    continue
                log().warning("stop-out %s at %.6g (entry %.6g)", sym, mark, entry)
                self.store.log_trade(sym, "stop", qty * mark, mark, res.get("tx_hash"))
                self.store.clear_entry(sym)

    def _flatten_to_stable(self, holdings, prices) -> None:
        for sym, qty in holdings.items():
            if sym == self.stable or qty <= 0:
                continue
            try:
                res = self.twak.swap(qty, sym, self.stable)
            except (SwapError, RuntimeError) as e:
                log().error("FLATTEN %s FAILED (still exposed): %s", sym, e)
                continue
            self.store.log_trade(sym, "kill", qty * prices.get(sym, 0.0),
                                 prices.get(sym, 0.0), res.get("tx_hash"))
            self.store.clear_entry(sym)

    def _snapshot_positions(self, holdings: dict, prices: dict) -> None:
        entries = self.store.get_entries()
        equity = self._equity(holdings, prices)
        out: list[dict] = []
        for sym, qty in holdings.items():
            if sym == self.stable or qty <= 0:
                continue
            price = prices.get(sym, 0.0)
            value = qty * price
            entry = entries.get(sym)
            pnl_pct = ((price - entry) / entry * 100) if entry else None
            out.append({
                "token": sym, "qty": qty, "price": price, "value": value,
                "weight": (value / equity) if equity > 0 else 0.0,
                "entry": entry, "pnl_pct": pnl_pct,
            })
        out.sort(key=lambda p: p["value"], reverse=True)
        # include the stable sleeve for a complete equity picture
        stable_qty = holdings.get(self.stable, 0.0)
        if stable_qty > 0:
            out.append({"token": self.stable, "qty": stable_qty, "price": 1.0,
                        "value": stable_qty,
                        "weight": (stable_qty / equity) if equity > 0 else 0.0,
                        "entry": None, "pnl_pct": None})
        self.store.set_positions(out)

    def _log(self, equity, hwm, dd, gov_k) -> None:
        self.store.log_cycle(equity, hwm, dd, gov_k, self.store.get_trade_count())


def build_engine(config_path: str = "config.yaml", mock: bool = False, live: bool = True) -> Engine:
    cfg = load_config(config_path, live=live and not mock)
    eligible = cfg["universe"]
    ex = cfg["execution"]
    stable = ex["stable"]
    cm = cfg["cmc"]
    cmc = CmcClient(
        eligible=eligible, mock=mock,
        url=cm["url"], quote_unit=cm["quote_unit"], tools=cm["tools"],
    )
    twak = Twak(
        stable=stable, chain=ex["chain"], slippage_pct=ex["slippage_pct"], mock=mock,
    )
    if mock:
        _px = {s: q["price"] for s, q in cmc._mock_quotes_full().items()}
        twak.price_fn = lambda t, _p=_px, _s=stable: 1.0 if t == _s else _p.get(t, 0.0)
    store = Store(cfg["infra"]["db_path"])
    return Engine(cfg=cfg, cmc=cmc, twak=twak, store=store)


def main() -> None:
    from dotenv import load_dotenv
    load_dotenv()
    setup_logging(logfile="logs/drawdown_governor.log")
    log().info("Drawdown Governor starting")

    engine = build_engine()
    engine.reconcile_startup()

    interval = engine.cfg["execution"]["loop_interval_minutes"]
    sched = BlockingScheduler(timezone="UTC")
    # coalesce + max_instances=1: never run two cycles at once; collapse a backlog
    # after downtime into a single catch-up run. misfire grace tolerates brief delays.
    sched.add_job(engine.cycle_safe, "interval", minutes=interval,
                  coalesce=True, max_instances=1, misfire_grace_time=300)
    engine.cycle_safe()  # run once immediately
    log().info("scheduler started: every %d min", interval)
    sched.start()


if __name__ == "__main__":
    main()
