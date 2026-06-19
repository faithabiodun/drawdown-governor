"""Scheduler + cycle orchestration. The 30-minute decision loop.

Order each cycle: read truth from chain -> governor -> signal -> size ->
cost-gated rebalance -> per-trade stops -> log. Deterministic downstream of the signal.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import yaml
from apscheduler.schedulers.blocking import BlockingScheduler

from . import risk, signal
from .data import CmcClient
from .execution import Twak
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

    # ---- one cycle ------------------------------------------------------------
    def cycle(self) -> None:
        c = self.cfg
        snapshot, fng = self.cmc.market_snapshot()   # one round trip: quotes + F&G
        prices = {s: q["price"] for s, q in snapshot.items()}
        holdings = self.twak.portfolio()             # on-chain truth (or paper in mock)

        equity = self._equity(holdings, prices)
        hwm = risk.update_hwm(self.store.get_hwm(), equity)
        self.store.set_hwm(hwm)
        dd = risk.drawdown(hwm, equity)

        # --- cooldown gate ---
        now = time.time()
        if now < self.store.get_cooldown_until():
            self._log(equity, hwm, dd, 0.0)
            return

        # --- governor / kill switch ---
        if risk.kill_switch_tripped(dd, self.d_soft):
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
            sigma_tok = risk.ewma_vol(
                hourly.get(sym, []), vt["ewma_lambda"], vt["sigma_floor"]
            )
            vtf = risk.vol_target_fraction(
                sigma_tok, sigma_target, vt["max_per_token"], vt["sigma_floor"]
            )
            targets[sym] = risk.position_weight(1.0, vtf, gov_k, conv)
        targets = risk.normalize_gross(targets, vt["gross_max"])

        # --- cost-gated rebalance ---
        band = self._rebalance_band(now)
        tc = self.store.get_trade_count()
        for sym in self.cmc.eligible:
            if sym == self.stable:
                continue
            cur = self._weight(sym, holdings, equity, prices)
            tgt = targets.get(sym, 0.0)
            delta = tgt - cur
            if abs(delta) > band and self._edge_beats_cost(sym, delta, equity):
                self._rebalance(sym, delta, equity, prices)
                tc += 1
        self.store.set_trade_count(tc)

        # --- per-trade stops ---
        self._enforce_stops(holdings, prices, c["risk"]["per_trade_stop"])

        self._log(equity, hwm, dd, gov_k)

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
            end = self.cfg["contest"].get("window_end_utc")
            # Simple heuristic: relax in the back third of the window.
            if end and now > self._back_third_start():
                return ex["rebalance_band_relaxed"]
        return ex["rebalance_band"]

    def _back_third_start(self) -> float:
        from datetime import datetime, timezone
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
        # Expected move proxy: the size of the rebalance gap itself must clear cost.
        return abs(delta) > cost

    def _rebalance(self, sym, delta, equity, prices) -> None:
        # `delta` is a target-minus-current weight; convert to a `from`-token amount.
        notional = abs(delta) * equity            # USD value to move
        price = prices.get(sym, 0.0)
        if price <= 0:
            return
        if delta > 0:
            # Buy `sym` with stable. Amount is in stable units (USD ~ stable price).
            res = self.twak.swap(notional, self.stable, sym)
            self.store.set_entry(sym, price)
            self.store.log_trade(sym, "buy", notional, price, res.get("tx_hash"))
        else:
            # Sell `sym` for stable. Amount is in `sym` token units.
            qty = notional / price
            res = self.twak.swap(qty, sym, self.stable)
            self.store.log_trade(sym, "sell", notional, price, res.get("tx_hash"))

    def _enforce_stops(self, holdings, prices, stop) -> None:
        entries = self.store.get_entries()
        for sym, entry in entries.items():
            mark = prices.get(sym, 0.0)
            qty = holdings.get(sym, 0.0)
            if qty > 0 and risk.stop_hit(entry, mark, stop):
                res = self.twak.swap(qty, sym, self.stable)   # sell full position (token units)
                self.store.log_trade(sym, "stop", qty * mark, mark, res.get("tx_hash"))
                self.store.clear_entry(sym)

    def _flatten_to_stable(self, holdings, prices) -> None:
        for sym, qty in holdings.items():
            if sym == self.stable or qty <= 0:
                continue
            res = self.twak.swap(qty, sym, self.stable)       # sell full position (token units)
            self.store.log_trade(sym, "kill", qty * prices.get(sym, 0.0), prices.get(sym, 0.0),
                                 res.get("tx_hash"))
            self.store.clear_entry(sym)

    def _log(self, equity, hwm, dd, gov_k) -> None:
        self.store.log_cycle(equity, hwm, dd, gov_k, self.store.get_trade_count())


def build_engine(config_path: str = "config.yaml", mock: bool = False) -> Engine:
    with open(config_path) as f:
        cfg = yaml.safe_load(f)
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
        # The paper model needs prices to convert between token units; stable == $1.
        _px = {s: q["price"] for s, q in cmc._mock_quotes_full().items()}
        twak.price_fn = lambda t, _p=_px, _s=stable: 1.0 if t == _s else _p.get(t, 0.0)
    store = Store(cfg["infra"]["db_path"])
    return Engine(cfg=cfg, cmc=cmc, twak=twak, store=store)


def main() -> None:
    engine = build_engine()
    interval = engine.cfg["execution"]["loop_interval_minutes"]
    sched = BlockingScheduler()
    sched.add_job(engine.cycle, "interval", minutes=interval, next_run_time=None)
    engine.cycle()  # run once immediately
    sched.start()


if __name__ == "__main__":
    main()
