"""Tests for the signal layer: ranking and trend-filter selection."""
from agent import signal
from agent.signal import TokenView


def _view(sym, r24, r7):
    return TokenView(symbol=sym, price=100.0, ret_24h=r24, ret_7d=r7, prices_hourly=[])


def test_rank_orders_by_combined_momentum():
    views = [_view("A", 0.10, 0.20), _view("B", -0.05, -0.10), _view("C", 0.02, 0.05)]
    ranked = signal.rank_candidates(views)
    assert [s for s, _ in ranked] == ["A", "C", "B"]


def test_rank_empty():
    assert signal.rank_candidates([]) == []


def test_trend_filter_drops_below_ema_and_caps_n():
    ranked = [("A", 2.0), ("B", 1.0), ("C", 0.5)]
    prices = {"A": 110, "B": 90, "C": 105}
    # Flat series -> EMA == 100. A and C are above, B is below and gets dropped.
    hourly = {"A": [100] * 30, "B": [100] * 30, "C": [100] * 30}
    out = signal.trend_filter_select(ranked, prices, hourly, n=5, ema_window=24)
    syms = [s for s, _ in out]
    assert syms == ["A", "C"]


def test_trend_filter_respects_n():
    ranked = [(s, 1.0) for s in "ABCDE"]
    prices = {s: 110 for s in "ABCDE"}
    hourly = {s: [100] * 30 for s in "ABCDE"}
    out = signal.trend_filter_select(ranked, prices, hourly, n=3, ema_window=24)
    assert len(out) == 3


def test_conviction_within_bounds():
    ranked = [("A", 2.0), ("B", 1.0)]
    prices = {"A": 110, "B": 110}
    hourly = {"A": [100] * 30, "B": [100] * 30}
    out = dict(signal.trend_filter_select(ranked, prices, hourly, n=5,
                                          conv_min=0.5, conv_max=1.0))
    assert all(0.5 <= c <= 1.0 for c in out.values())
    assert out["A"] == 1.0 and out["B"] == 0.5   # strongest gets max, weakest min


def test_risk_switch_and_top_n():
    assert signal.risk_switch(10) == 0.5         # extreme fear halves budget
    assert signal.risk_switch(55) == 1.0
    assert signal.top_n(90, base_n=5) == 3       # extreme greed cuts breadth
    assert signal.top_n(55, base_n=5) == 5
