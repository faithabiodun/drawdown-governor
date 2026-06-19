"""Tests for the deterministic risk engine. This is the part that must be provably
correct before the live window — the governor must never allow a path to 30%.
"""
import math

from agent import risk


def test_governor_curve_matches_spec_table():
    # (DD, expected governor_k) from the design table, p=1.5, d_soft=0.22.
    cases = [
        (0.00, 1.00),
        (0.05, 0.68),
        (0.11, 0.35),
        (0.16, 0.14),
        (0.20, 0.027),
    ]
    for dd, expected in cases:
        k = risk.governor_k(dd, d_soft=0.22, p=1.5)
        assert abs(k - expected) < 0.02, f"DD={dd}: got {k}, expected ~{expected}"


def test_governor_zero_at_soft_cap():
    assert risk.governor_k(0.22, d_soft=0.22) == 0.0
    assert risk.governor_k(0.30, d_soft=0.22) == 0.0


def test_kill_switch_trips_at_soft_cap():
    assert not risk.kill_switch_tripped(0.2199, 0.22)
    assert risk.kill_switch_tripped(0.22, 0.22)
    assert risk.kill_switch_tripped(0.25, 0.22)


def test_drawdown_never_negative():
    assert risk.drawdown(100, 120) == 0.0     # above HWM
    assert math.isclose(risk.drawdown(100, 78), 0.22)


def test_hwm_only_ratchets_up():
    hwm = risk.update_hwm(None, 100)
    assert hwm == 100
    hwm = risk.update_hwm(hwm, 90)
    assert hwm == 100
    hwm = risk.update_hwm(hwm, 110)
    assert hwm == 110


def test_vol_target_caps_per_token():
    # A very calm token would size huge without the cap.
    f = risk.vol_target_fraction(sigma_token=0.001, sigma_target=0.012, max_per_token=0.20)
    assert f == 0.20


def test_vol_target_floor_prevents_blowup():
    # sigma_token below floor is clamped to the floor.
    # max_per_token high enough that the floor (not the cap) is what's exercised.
    f = risk.vol_target_fraction(sigma_token=0.0, sigma_target=0.012, sigma_floor=0.002, max_per_token=10.0)
    assert math.isclose(f, 0.012 / 0.002)


def test_ewma_vol_floor():
    flat = [100.0] * 50
    assert risk.ewma_vol(flat, floor=0.002) == 0.002


def test_normalize_gross_scales_down_only():
    t = {"A": 0.6, "B": 0.6}            # gross 1.2 > 1.0
    out = risk.normalize_gross(t, gross_max=1.0)
    assert math.isclose(sum(out.values()), 1.0)
    # Under-budget set is untouched.
    t2 = {"A": 0.3, "B": 0.2}
    assert risk.normalize_gross(t2, 1.0) == t2


def test_stop_hit():
    assert risk.stop_hit(entry_price=100, mark_price=91, stop=0.08)      # down 9%
    assert not risk.stop_hit(entry_price=100, mark_price=93, stop=0.08)  # down 7%


def test_position_weight_composes():
    w = risk.position_weight(direction=1.0, vtf=0.2, gov_k=0.5, conviction=0.8)
    assert math.isclose(w, 0.08)
