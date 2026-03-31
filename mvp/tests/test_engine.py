"""
Tests for SignalEngine indicators and signal generation.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
import pytest

from app.engine import SignalEngine, rsi, bollinger_bands, detect_fvg, sma, ema


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_df(closes, highs=None, lows=None):
    n = len(closes)
    c = pd.Series(closes, dtype=float)
    h = pd.Series(highs if highs else [x + 0.001 for x in closes], dtype=float)
    lo = pd.Series(lows if lows else [x - 0.001 for x in closes], dtype=float)
    return pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=n, freq="h"),
        "open": c,
        "high": h,
        "low": lo,
        "close": c,
        "volume": [100] * n,
    })


# ── RSI ───────────────────────────────────────────────────────────────────────

class TestRSI:
    def test_returns_series_same_length(self):
        s = pd.Series([1.08 + i * 0.001 for i in range(30)], dtype=float)
        assert len(rsi(s, 14)) == len(s)

    def test_overbought_trending_up(self):
        s = pd.Series([1.0 + i * 0.01 for i in range(40)], dtype=float)
        assert rsi(s, 14).dropna().iloc[-1] > 70

    def test_oversold_trending_down(self):
        s = pd.Series([2.0 - i * 0.01 for i in range(40)], dtype=float)
        assert rsi(s, 14).dropna().iloc[-1] < 30

    def test_range_0_to_100(self):
        s = pd.Series([1.0 + (i % 5) * 0.01 for i in range(50)], dtype=float)
        r = rsi(s, 14).dropna()
        assert (r >= 0).all() and (r <= 100).all()


# ── Bollinger Bands ───────────────────────────────────────────────────────────

class TestBollingerBands:
    def test_upper_above_mid_above_lower(self):
        s = pd.Series([1.08 + i * 0.001 for i in range(30)], dtype=float)
        mid, upper, lower = bollinger_bands(s, 20, 2)
        valid = ~mid.isna()
        assert (upper[valid] >= mid[valid]).all()
        assert (mid[valid] >= lower[valid]).all()

    def test_width_proportional_to_volatility(self):
        calm = pd.Series([1.08] * 30 + [1.081] * 30, dtype=float)
        volatile = pd.Series([1.08 + (i % 2) * 0.01 for i in range(60)], dtype=float)
        _, uc, lc = bollinger_bands(calm, 20)
        _, uv, lv = bollinger_bands(volatile, 20)
        assert (uv - lv).dropna().mean() > (uc - lc).dropna().mean()


# ── FVG ───────────────────────────────────────────────────────────────────────

class TestFVG:
    def test_bullish_fvg_detected(self):
        closes = [1.079, 1.080, 1.083]
        highs  = [1.080, 1.081, 1.084]
        lows   = [1.078, 1.079, 1.082]
        df = _make_df(closes, highs, lows)
        assert detect_fvg(df).iloc[2] == True

    def test_no_fvg_overlapping_wicks(self):
        closes = [1.080, 1.079, 1.081]
        highs  = [1.083, 1.082, 1.084]
        lows   = [1.077, 1.076, 1.078]
        df = _make_df(closes, highs, lows)
        assert detect_fvg(df).iloc[2] == False

    def test_bearish_fvg_detected(self):
        closes = [1.084, 1.082, 1.079]
        highs  = [1.085, 1.083, 1.080]
        lows   = [1.083, 1.081, 1.078]
        df = _make_df(closes, highs, lows)
        assert detect_fvg(df).iloc[2] == True

    def test_correct_length(self):
        df = _make_df([1.08 + i * 0.001 for i in range(10)])
        assert len(detect_fvg(df)) == 10


# ── SignalEngine ──────────────────────────────────────────────────────────────

class TestSignalEngine:
    def setup_method(self):
        self.eng = SignalEngine()

    def test_load_sample_returns_dataframe(self):
        df = self.eng.load_sample()
        assert isinstance(df, pd.DataFrame) and len(df) > 0
        assert "close" in df.columns

    def test_evaluate_adds_classic_columns(self):
        result = self.eng.evaluate(self.eng.load_sample())
        for col in ("ema_fast", "sma_slow", "rsi_val", "bb_upper", "bb_lower", "fvg"):
            assert col in result.columns, f"Missing: {col}"

    def test_evaluate_adds_smc_columns(self):
        result = self.eng.evaluate(self.eng.load_sample())
        for col in ("order_block", "bos", "liq_sweep", "pd_zone"):
            assert col in result.columns, f"Missing: {col}"

    def test_evaluate_adds_fib_sr_columns(self):
        result = self.eng.evaluate(self.eng.load_sample())
        for col in ("fib_conf", "near_sr"):
            assert col in result.columns, f"Missing: {col}"

    def test_run_on_sample_returns_dict(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        assert isinstance(sig, dict) and "direction" in sig

    def test_demo_force_always_fires(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        assert sig is not None

    def test_signal_with_direction_has_prices(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        if sig["direction"] is not None:
            assert sig["entry_price"] is not None
            assert sig["sl_price"] is not None
            assert len(sig["tp_prices"]) > 0

    def test_signal_lots_positive_when_trade(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        if sig["direction"] is not None:
            assert sig["position_size_lots"] > 0

    def test_no_direction_when_low_confidence(self):
        df = self.eng.evaluate(self.eng.load_sample())
        row = df.iloc[-1].copy()
        # Force all SMC indicators off so confidence stays 0
        row["bos"] = 0
        row["order_block"] = "none"
        row["liq_sweep"] = 0
        row["fvg"] = False
        row["fib_conf"] = False
        row["near_sr"] = False
        row["engulfing"] = 0
        row["pin_bar"] = 0
        row["ema_fast"] = 1.0
        row["sma_slow"] = 1.1   # ema < sma → SHORT direction but 0 confidence
        sig = self.eng.generate_signal_from_row(row, demo_force=False)
        assert sig["direction"] is None or sig["confidence_score"] < 60

    def test_tp_is_2r_long(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        if sig["direction"] == "LONG":
            dist = sig["entry_price"] - sig["sl_price"]
            assert abs(sig["tp_prices"][0] - round(sig["entry_price"] + dist * 2, 5)) < 0.00002

    def test_tp_is_2r_short(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        if sig["direction"] == "SHORT":
            dist = sig["sl_price"] - sig["entry_price"]
            assert abs(sig["tp_prices"][0] - round(sig["entry_price"] - dist * 2, 5)) < 0.00002

    def test_confidence_breakdown_keys(self):
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        bk = sig.get("confidence_breakdown", {})
        for k in ("smc_ob", "bos", "liq_sweep", "fvg", "fib", "sr", "price_action", "ma", "rsi"):
            assert k in bk, f"Missing breakdown key: {k}"

    def test_signal_json_serializable(self):
        """All signal values must be JSON-serialisable (no numpy types)."""
        import json
        sig = self.eng.run_on_sample(account_equity=10_000, demo_force=True)
        json.dumps(sig)   # must not raise
