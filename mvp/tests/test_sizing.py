"""
Tests for compute_position_size.
Math: risk = equity * 1%  |  lots = risk / (stop_pips * gbp_pip_value)
GBP pip value for GBPUSD = £7.90 per standard lot
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.sizing import compute_position_size


# ── Happy path ────────────────────────────────────────────────────────────────

def test_standard_long():
    # risk=100, stop=50 pips, pip_val=7.90 → loss/lot=395 → lots=100/395=0.25
    r = compute_position_size(10_000, 1.0850, 1.0800)
    assert r["lots"] == 0.25
    assert r["risk_dollars"] == 100.0


def test_standard_short():
    # same distance reversed
    r = compute_position_size(10_000, 1.0800, 1.0850)
    assert r["lots"] == 0.25
    assert r["risk_dollars"] == 100.0


def test_risk_scales_with_equity():
    r = compute_position_size(50_000, 1.0850, 1.0800)
    assert r["risk_dollars"] == 500.0
    # 500 / (50 * 7.90) = 500 / 395 = 1.27
    assert r["lots"] == 1.27


def test_wide_stop_reduces_lots():
    # 200 pip stop → lots = 100 / (200 * 7.90) = 100/1580 = 0.063 → 0.06
    r = compute_position_size(10_000, 1.1000, 1.0800)
    assert r["lots"] == 0.06


def test_tight_stop_no_min_clip():
    # 1 pip stop → lots = 100 / (1 * 7.90) = 12.66
    r = compute_position_size(10_000, 1.0801, 1.0800)
    assert r["lots"] == 12.66


def test_very_small_equity_enforces_min_lot():
    # risk = £1; 50 pip stop → lots = 1/395 = 0.003 → floored to 0.01
    r = compute_position_size(100, 1.0850, 1.0800)
    assert r["lots"] == 0.01


# ── Edge / guard cases ────────────────────────────────────────────────────────

def test_zero_stop_distance_returns_zero():
    r = compute_position_size(10_000, 1.0850, 1.0850)
    assert r["lots"] == 0.0
    assert r["risk_dollars"] == 0.0


def test_stop_below_pip_returns_zero():
    r = compute_position_size(10_000, 1.08501, 1.08500)   # 0.1 pip
    assert r["lots"] == 0.0


def test_zero_equity_returns_zero():
    r = compute_position_size(0, 1.0850, 1.0800)
    assert r["lots"] == 0.0


def test_negative_equity_returns_zero():
    r = compute_position_size(-5000, 1.0850, 1.0800)
    assert r["lots"] == 0.0


def test_negative_entry_returns_zero():
    r = compute_position_size(10_000, -1.0, 1.0800)
    assert r["lots"] == 0.0


def test_negative_stop_returns_zero():
    r = compute_position_size(10_000, 1.0850, -1.0)
    assert r["lots"] == 0.0


def test_result_keys():
    r = compute_position_size(10_000, 1.0850, 1.0800)
    assert "lots" in r and "risk_dollars" in r


def test_lots_rounded_to_two_decimals():
    r = compute_position_size(10_000, 1.0850, 1.0800)
    assert r["lots"] == round(r["lots"], 2)
