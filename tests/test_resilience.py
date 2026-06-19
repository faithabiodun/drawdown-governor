"""Retry/backoff behavior and the data-layer fail-safes."""
import pytest

from agent import net
from agent.data import CmcClient


def test_with_retries_succeeds_after_transient(monkeypatch):
    monkeypatch.setattr(net.time, "sleep", lambda *_: None)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("boom")
        return "ok"

    assert net.with_retries(flaky, attempts=3, label="t") == "ok"
    assert calls["n"] == 3


def test_with_retries_reraises_after_exhausting(monkeypatch):
    monkeypatch.setattr(net.time, "sleep", lambda *_: None)

    def always_fail():
        raise TimeoutError("nope")

    with pytest.raises(TimeoutError):
        net.with_retries(always_fail, attempts=2, label="t")


def test_validate_quotes_drops_bad_prices():
    c = CmcClient(eligible=["A", "B", "C"])
    snap = {
        "A": {"price": 10.0, "pct_24h": 1, "pct_7d": 2},
        "B": {"price": 0.0, "pct_24h": 0, "pct_7d": 0},     # bad
        "C": {"price": -5, "pct_24h": 0, "pct_7d": 0},      # bad
    }
    clean = c._validate_quotes(snap)
    assert set(clean) == {"A"}


def test_validate_quotes_raises_when_all_bad():
    c = CmcClient(eligible=["A"])
    with pytest.raises(ValueError):
        c._validate_quotes({"A": {"price": 0.0}})


def test_validate_fng_clamps_out_of_range():
    c = CmcClient(eligible=["A"])
    assert c._validate_fng(150) == 50.0
    assert c._validate_fng("garbage") == 50.0
    assert c._validate_fng(73) == 73.0
