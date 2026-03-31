"""
all_indicators.py — Unified indicator library.

Covers: RSI · MACD · Bollinger Bands · FVG · MA stack · Volume
Plus re-exports: SMC · Fibonacci · Price Action · S/R (from sibling modules)

All functions expect a pandas DataFrame with columns:
  open, high, low, close, volume  (float, chronological order)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .smc import (
    detect_order_blocks,
    detect_bos,
    detect_choch,
    detect_liquidity_sweep,
    detect_premium_discount,
)
from .fibonacci import (
    find_swing_points,
    detect_fib_confluence,
    detect_sr_levels,
    detect_near_sr,
)
from .price_action import (
    detect_engulfing,
    detect_pin_bar,
    detect_inside_bar,
    detect_doji,
)


# ── Moving Averages ────────────────────────────────────────────────────────────

def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(window=period).mean()


def compute_ma_stack(df: pd.DataFrame) -> dict:
    """
    Compute EMA 9/21/50/200 and SMA 50/200.
    Returns dict with Series + alignment bias.

    Bullish stack: EMA9 > EMA21 > EMA50 > EMA200
    Bearish stack: EMA9 < EMA21 < EMA50 < EMA200
    """
    close = df["close"]
    e9    = ema(close, 9)
    e21   = ema(close, 21)
    e50   = ema(close, 50)
    e200  = ema(close, 200)
    s50   = sma(close, 50)
    s200  = sma(close, 200)

    last_e9  = float(e9.iloc[-1])
    last_e21 = float(e21.iloc[-1])
    last_e50 = float(e50.iloc[-1])
    last_e200= float(e200.iloc[-1])
    last_price = float(close.iloc[-1])

    bullish_stack = (last_e9 > last_e21 > last_e50 > last_e200)
    bearish_stack = (last_e9 < last_e21 < last_e50 < last_e200)
    price_above_200 = last_price > last_e200

    # Golden cross / death cross (EMA50 vs EMA200)
    golden_cross = (float(e50.iloc[-1]) > float(e200.iloc[-1]) and
                    float(e50.iloc[-2]) <= float(e200.iloc[-2])) if len(df) >= 2 else False
    death_cross  = (float(e50.iloc[-1]) < float(e200.iloc[-1]) and
                    float(e50.iloc[-2]) >= float(e200.iloc[-2])) if len(df) >= 2 else False

    if bullish_stack:
        bias = "bullish"
    elif bearish_stack:
        bias = "bearish"
    else:
        bias = "mixed"

    return {
        "ema9":  last_e9,  "ema21": last_e21,
        "ema50": last_e50, "ema200": last_e200,
        "sma50": float(s50.iloc[-1]), "sma200": float(s200.iloc[-1]),
        "bias": bias,
        "price_above_200ema": price_above_200,
        "golden_cross": golden_cross,
        "death_cross":  death_cross,
        "bullish_stack": bullish_stack,
        "bearish_stack": bearish_stack,
    }


# ── RSI ───────────────────────────────────────────────────────────────────────

def compute_rsi(df: pd.DataFrame, period: int = 14) -> dict:
    """
    Classic Wilder RSI.
    Returns current value, zone, divergence hint.
    """
    delta  = df["close"].diff()
    gain   = delta.clip(lower=0)
    loss   = (-delta).clip(lower=0)
    avg_g  = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_l  = loss.ewm(alpha=1/period, adjust=False).mean()
    rs     = avg_g / avg_l.replace(0, np.nan)
    rsi    = 100 - (100 / (1 + rs))

    val = float(rsi.iloc[-1])
    if val >= 70:
        zone = "overbought"
    elif val <= 30:
        zone = "oversold"
    elif val >= 55:
        zone = "bullish_momentum"
    elif val <= 45:
        zone = "bearish_momentum"
    else:
        zone = "neutral"

    # Simple hidden bullish divergence check (price lower low, RSI higher low)
    divergence = "none"
    if len(rsi) >= 5:
        rsi_vals   = rsi.values[-5:]
        close_vals = df["close"].values[-5:]
        if close_vals[-1] < close_vals[0] and rsi_vals[-1] > rsi_vals[0]:
            divergence = "bullish_divergence"
        elif close_vals[-1] > close_vals[0] and rsi_vals[-1] < rsi_vals[0]:
            divergence = "bearish_divergence"

    return {"value": round(val, 2), "zone": zone, "divergence": divergence}


# ── MACD ──────────────────────────────────────────────────────────────────────

def compute_macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    """
    Standard MACD (12/26/9).
    Returns macd_line, signal_line, histogram, cross type.
    """
    close      = df["close"]
    ema_fast   = ema(close, fast)
    ema_slow   = ema(close, slow)
    macd_line  = ema_fast - ema_slow
    sig_line   = ema(macd_line, signal)
    histogram  = macd_line - sig_line

    macd_val  = float(macd_line.iloc[-1])
    sig_val   = float(sig_line.iloc[-1])
    hist_val  = float(histogram.iloc[-1])

    # Crossover detection (last 2 bars)
    cross = "none"
    if len(macd_line) >= 2:
        prev_macd = float(macd_line.iloc[-2])
        prev_sig  = float(sig_line.iloc[-2])
        if prev_macd <= prev_sig and macd_val > sig_val:
            cross = "bullish_cross"
        elif prev_macd >= prev_sig and macd_val < sig_val:
            cross = "bearish_cross"

    above_zero = macd_val > 0
    histogram_expanding = abs(hist_val) > abs(float(histogram.iloc[-2])) if len(histogram) >= 2 else False

    return {
        "macd":      round(macd_val, 6),
        "signal":    round(sig_val, 6),
        "histogram": round(hist_val, 6),
        "cross":     cross,
        "above_zero":          above_zero,
        "histogram_expanding": histogram_expanding,
        "bias": "bullish" if macd_val > sig_val else "bearish",
    }


# ── Bollinger Bands ───────────────────────────────────────────────────────────

def compute_bollinger(df: pd.DataFrame, period: int = 20, std_dev: float = 2.0) -> dict:
    """
    Standard Bollinger Bands (20, 2σ).
    Returns upper, middle, lower, %B, bandwidth, squeeze, position.
    """
    close  = df["close"]
    mid    = sma(close, period)
    std    = close.rolling(window=period).std()
    upper  = mid + std_dev * std
    lower  = mid - std_dev * std

    last_close = float(close.iloc[-1])
    last_upper = float(upper.iloc[-1])
    last_lower = float(lower.iloc[-1])
    last_mid   = float(mid.iloc[-1])
    last_std   = float(std.iloc[-1])

    band_width = (last_upper - last_lower) / last_mid if last_mid else 0
    pct_b = (last_close - last_lower) / (last_upper - last_lower) if (last_upper - last_lower) else 0.5

    # Squeeze: bandwidth < 20-period average bandwidth
    bw_series  = (upper - lower) / mid
    avg_bw     = float(bw_series.rolling(20).mean().iloc[-1]) if len(bw_series) >= 20 else band_width
    squeeze    = band_width < avg_bw * 0.75

    if last_close > last_upper:
        position = "above_upper"    # overbought / breakout
    elif last_close < last_lower:
        position = "below_lower"    # oversold / breakdown
    elif pct_b > 0.8:
        position = "near_upper"
    elif pct_b < 0.2:
        position = "near_lower"
    else:
        position = "inside"

    return {
        "upper":      round(last_upper, 6),
        "middle":     round(last_mid, 6),
        "lower":      round(last_lower, 6),
        "pct_b":      round(pct_b, 4),
        "bandwidth":  round(band_width, 4),
        "squeeze":    squeeze,
        "position":   position,
    }


# ── FVG — Fair Value Gap ──────────────────────────────────────────────────────

def detect_fvg(df: pd.DataFrame, min_gap_pct: float = 0.001) -> dict:
    """
    Fair Value Gap: 3-candle pattern where candle[i] and candle[i-2] don't overlap.

    Bullish FVG:  candle[i].low  > candle[i-2].high  (gap up)
    Bearish FVG:  candle[i].high < candle[i-2].low   (gap down)

    Returns the most recent FVG (if any) within the last 20 candles.
    """
    highs  = df["high"].values
    lows   = df["low"].values
    closes = df["close"].values
    n      = len(df)
    last_price = closes[-1] if n > 0 else 0

    latest = {"type": "none", "gap_high": None, "gap_low": None,
              "filled": False, "bars_ago": None}

    for i in range(n - 1, max(n - 21, 1), -1):
        if i < 2:
            break
        gap_high = highs[i - 2]
        gap_low  = lows[i - 2]
        curr_low = lows[i]
        curr_high = highs[i]

        # Bullish FVG
        if curr_low > gap_high:
            gap_size = (curr_low - gap_high) / gap_high
            if gap_size >= min_gap_pct:
                filled = last_price < curr_low   # price retraced into gap
                latest = {
                    "type": "bullish",
                    "gap_low": round(gap_high, 6),
                    "gap_high": round(curr_low, 6),
                    "gap_size_pct": round(gap_size * 100, 3),
                    "filled": filled,
                    "bars_ago": n - 1 - i,
                }
                break

        # Bearish FVG
        if curr_high < gap_low:
            gap_size = (gap_low - curr_high) / gap_low
            if gap_size >= min_gap_pct:
                filled = last_price > curr_high
                latest = {
                    "type": "bearish",
                    "gap_high": round(gap_low, 6),
                    "gap_low": round(curr_high, 6),
                    "gap_size_pct": round(gap_size * 100, 3),
                    "filled": filled,
                    "bars_ago": n - 1 - i,
                }
                break

    return latest


# ── Volume Analysis ───────────────────────────────────────────────────────────

def compute_volume_analysis(df: pd.DataFrame, period: int = 20) -> dict:
    """
    Volume relative to its moving average.
    Returns ratio and whether current bar is a volume spike.
    """
    vol     = df["volume"]
    avg_vol = sma(vol, period)
    last_vol  = float(vol.iloc[-1])
    last_avg  = float(avg_vol.iloc[-1]) if not np.isnan(avg_vol.iloc[-1]) else last_vol
    ratio     = last_vol / last_avg if last_avg > 0 else 1.0
    spike     = ratio > 1.5
    is_bullish_volume = float(df["close"].iloc[-1]) > float(df["open"].iloc[-1])
    return {
        "current":  round(last_vol, 2),
        "average":  round(last_avg, 2),
        "ratio":    round(ratio, 3),
        "spike":    spike,
        "bullish_candle": is_bullish_volume,
    }


# ── Full Indicator Suite ───────────────────────────────────────────────────────

def run_all(df: pd.DataFrame) -> dict:
    """
    Run every indicator on the DataFrame and return a flat results dict.
    Designed to be consumed by crypto_engine.py scorer.
    """
    if len(df) < 50:
        raise ValueError(f"Need at least 50 candles, got {len(df)}")

    last_close = float(df["close"].iloc[-1])
    last_open  = float(df["open"].iloc[-1])
    last_high  = float(df["high"].iloc[-1])
    last_low   = float(df["low"].iloc[-1])

    # ── Core indicators ──
    rsi   = compute_rsi(df)
    macd  = compute_macd(df)
    bb    = compute_bollinger(df)
    ma    = compute_ma_stack(df)
    fvg   = detect_fvg(df)
    vol   = compute_volume_analysis(df)

    # ── SMC ──
    ob_series    = detect_order_blocks(df)
    bos_series   = detect_bos(df)
    choch_series = detect_choch(df)
    sweep_series = detect_liquidity_sweep(df)
    pd_series    = detect_premium_discount(df)

    last_ob    = ob_series.iloc[-1]
    last_bos   = int(bos_series.iloc[-1])
    last_choch = int(choch_series.iloc[-1])
    last_sweep = int(sweep_series.iloc[-1])
    last_pd    = pd_series.iloc[-1]

    # ── Fibonacci ──
    swings      = find_swing_points(df)
    fib_conf    = bool(detect_fib_confluence(df).iloc[-1])
    near_sr     = bool(detect_near_sr(df).iloc[-1])
    sr_levels   = detect_sr_levels(df)

    # ── Price Action ──
    engulf  = int(detect_engulfing(df).iloc[-1])
    pin     = int(detect_pin_bar(df).iloc[-1])
    inside  = int(detect_inside_bar(df).iloc[-1])
    doji    = int(detect_doji(df).iloc[-1])

    return {
        # Price context
        "price":      last_close,
        "open":       last_open,
        "high":       last_high,
        "low":        last_low,
        "candle_bias": "bullish" if last_close > last_open else "bearish",

        # RSI
        "rsi": rsi,

        # MACD
        "macd": macd,

        # Bollinger Bands
        "bollinger": bb,

        # Moving Averages
        "ma": ma,

        # FVG
        "fvg": fvg,

        # Volume
        "volume": vol,

        # SMC
        "smc": {
            "order_block":      last_ob,
            "bos":              last_bos,
            "choch":            last_choch,
            "liquidity_sweep":  last_sweep,
            "zone":             last_pd,
        },

        # Fibonacci
        "fibonacci": {
            "swing_high":   swings.swing_high,
            "swing_low":    swings.swing_low,
            "fib_levels":   swings.fib_levels,
            "confluence":   fib_conf,
        },

        # Support & Resistance
        "sr": {
            "levels":   sr_levels,
            "near_key": near_sr,
        },

        # Price Action
        "price_action": {
            "engulfing": engulf,
            "pin_bar":   pin,
            "inside_bar":inside,
            "doji":      doji,
        },
    }
