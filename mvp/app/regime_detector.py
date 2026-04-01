"""
regime_detector.py — Market regime classification for signal quality gating.

Regime Labels:
  TRENDING   — Strong directional move (high ADX, aligned MAs, expanding BB)
  RANGING    — Low volatility consolidation (low ADX, tight BB, oscillating price)
  VOLATILE   — High ATR spike, wide BB, erratic price (avoid directional signals)
  BREAKOUT   — BB squeeze release + volume surge + ADX starting to rise

How it's used:
  • Appended to every signal as signal["regime"]
  • RANGING: confidence penalty -5 pts (weak follow-through)
  • VOLATILE: blocks signal entirely (unpredictable direction)
  • TRENDING: confidence bonus +5 pts (momentum trades)
  • BREAKOUT: confidence bonus +3 pts (early momentum)

Usage:
  from .regime_detector import detect_regime, apply_regime_adjustment

  regime_info = detect_regime(df)
  adjusted_conf, blocked, reason = apply_regime_adjustment(regime_info, confidence, direction)
"""

from __future__ import annotations

import logging
import numpy as np
import pandas as pd

log = logging.getLogger("baye.regime")

# ── Thresholds ─────────────────────────────────────────────────────────────────

ADX_TREND_MIN       = 25.0   # ADX > 25 = trending market
ADX_RANGE_MAX       = 20.0   # ADX < 20 = ranging / low momentum
BB_SQUEEZE_RATIO    = 0.75   # BB bandwidth < 75% of 20-period avg = squeeze
BB_EXPANSION_RATIO  = 1.30   # BB bandwidth > 130% of avg = expansion
ATR_VOLATILE_MULT   = 2.0    # ATR > 2× 20-period avg ATR = high volatility spike
VOL_SURGE_RATIO     = 1.5    # Volume > 1.5× avg = surge (supports breakout)

# Confidence adjustments per regime
_REGIME_ADJUSTMENTS = {
    "TRENDING":  +5.0,
    "BREAKOUT":  +3.0,
    "RANGING":   -5.0,
    "VOLATILE":  -99.0,  # effectively blocks (will be filtered in apply_regime_adjustment)
}


# ── ADX Calculation ────────────────────────────────────────────────────────────

def _compute_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """
    Wilder's ADX. Returns a Series of ADX values (0–100).
    Requires: high, low, close columns.
    """
    high  = df["high"]
    low   = df["low"]
    close = df["close"]

    # True Range
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low  - close.shift(1)).abs()
    tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    # Directional movement
    plus_dm  = high.diff()
    minus_dm = -low.diff()
    plus_dm  = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    # Smoothed via Wilder EMA (alpha = 1/period)
    alpha = 1.0 / period
    atr_s  = tr.ewm(alpha=alpha, adjust=False).mean()
    pdm_s  = plus_dm.ewm(alpha=alpha, adjust=False).mean()
    ndm_s  = minus_dm.ewm(alpha=alpha, adjust=False).mean()

    # DI lines
    pdi = 100 * pdm_s / atr_s.replace(0, np.nan)
    ndi = 100 * ndm_s / atr_s.replace(0, np.nan)

    # DX → ADX
    dx  = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
    adx = dx.ewm(alpha=alpha, adjust=False).mean()

    return adx.fillna(0)


def _compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR via Wilder's method."""
    high  = df["high"]
    low   = df["low"]
    close = df["close"]
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low  - close.shift(1)).abs()
    tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0/period, adjust=False).mean().fillna(0)


def _compute_bb_bandwidth(df: pd.DataFrame, period: int = 20, std_dev: float = 2.0) -> pd.Series:
    """Bollinger Band bandwidth = (upper - lower) / middle."""
    close = df["close"]
    mid   = close.rolling(period).mean()
    std   = close.rolling(period).std()
    upper = mid + std_dev * std
    lower = mid - std_dev * std
    return ((upper - lower) / mid.replace(0, np.nan)).fillna(0)


# ── Core regime detection ──────────────────────────────────────────────────────

def detect_regime(df: pd.DataFrame, adx_period: int = 14) -> dict:
    """
    Classify current market regime from OHLCV data.

    Returns:
    {
        "regime":         "TRENDING" | "RANGING" | "VOLATILE" | "BREAKOUT",
        "adx":            float,       # current ADX value
        "atr":            float,       # current ATR
        "atr_ratio":      float,       # current ATR / avg ATR (>1 = elevated vol)
        "bb_bandwidth":   float,       # current BB bandwidth
        "bb_squeeze":     bool,        # True if bandwidth < 75% of 20-bar avg
        "bb_expansion":   bool,        # True if bandwidth > 130% of 20-bar avg
        "trend_direction":"bullish"|"bearish"|"neutral",
        "adx_rising":     bool,        # ADX was lower last 3 bars (momentum building)
        "volume_surge":   bool,        # volume > 1.5× 20-bar avg
    }
    """
    if len(df) < 30:
        return {
            "regime": "UNKNOWN", "adx": 0, "atr": 0, "atr_ratio": 1,
            "bb_bandwidth": 0, "bb_squeeze": False, "bb_expansion": False,
            "trend_direction": "neutral", "adx_rising": False, "volume_surge": False,
        }

    # ── Compute indicators ────────────────────────────────────────────────────
    adx_series = _compute_adx(df, period=adx_period)
    atr_series = _compute_atr(df, period=adx_period)
    bb_bw      = _compute_bb_bandwidth(df)

    current_adx = float(adx_series.iloc[-1])
    current_atr = float(atr_series.iloc[-1])
    current_bw  = float(bb_bw.iloc[-1])

    # ATR relative to its 20-period average
    avg_atr   = float(atr_series.tail(20).mean())
    atr_ratio = current_atr / avg_atr if avg_atr > 0 else 1.0

    # BB bandwidth relative to its 20-period average
    avg_bw      = float(bb_bw.tail(20).mean())
    bb_squeeze  = current_bw < (avg_bw * BB_SQUEEZE_RATIO)
    bb_expansion = current_bw > (avg_bw * BB_EXPANSION_RATIO)

    # ADX rising? (average last 3 bars < current)
    adx_rising = False
    if len(adx_series) >= 4:
        adx_3bar_avg = float(adx_series.iloc[-4:-1].mean())
        adx_rising   = current_adx > adx_3bar_avg * 1.05

    # Trend direction from +DI / -DI (recompute simplified)
    close = df["close"]
    ema_fast = close.ewm(span=9, adjust=False).mean()
    ema_slow = close.ewm(span=21, adjust=False).mean()
    if float(ema_fast.iloc[-1]) > float(ema_slow.iloc[-1]):
        trend_direction = "bullish"
    elif float(ema_fast.iloc[-1]) < float(ema_slow.iloc[-1]):
        trend_direction = "bearish"
    else:
        trend_direction = "neutral"

    # Volume surge
    volume_surge = False
    if "volume" in df.columns:
        vol = df["volume"]
        avg_vol = float(vol.tail(20).mean())
        cur_vol = float(vol.iloc[-1])
        volume_surge = (cur_vol > avg_vol * VOL_SURGE_RATIO) and avg_vol > 0

    # ── Regime classification logic ───────────────────────────────────────────
    #
    # Priority order: VOLATILE > BREAKOUT > TRENDING > RANGING
    #
    # VOLATILE:  ATR spike (>2× avg) regardless of ADX
    # BREAKOUT:  BB squeeze → expansion + ADX starting to rise + volume surge
    # TRENDING:  High ADX (>25) + BB expansion (or neutral)
    # RANGING:   Low ADX (<20) + BB squeeze/narrow

    if atr_ratio >= ATR_VOLATILE_MULT:
        regime = "VOLATILE"

    elif bb_expansion and adx_rising and volume_surge:
        regime = "BREAKOUT"

    elif current_adx >= ADX_TREND_MIN:
        regime = "TRENDING"

    elif current_adx <= ADX_RANGE_MAX and bb_squeeze:
        regime = "RANGING"

    elif current_adx <= ADX_RANGE_MAX:
        regime = "RANGING"

    else:
        # Mixed / transitional
        regime = "TRENDING" if current_adx > 22 else "RANGING"

    log.debug(
        f"[regime] ADX={current_adx:.1f} ATR_ratio={atr_ratio:.2f} "
        f"BB_bw={current_bw:.4f} squeeze={bb_squeeze} → {regime}"
    )

    return {
        "regime":           regime,
        "adx":              round(current_adx, 2),
        "atr":              round(current_atr, 6),
        "atr_ratio":        round(atr_ratio, 3),
        "bb_bandwidth":     round(current_bw, 6),
        "bb_squeeze":       bb_squeeze,
        "bb_expansion":     bb_expansion,
        "trend_direction":  trend_direction,
        "adx_rising":       adx_rising,
        "volume_surge":     volume_surge,
    }


# ── Signal quality gate ────────────────────────────────────────────────────────

def apply_regime_adjustment(
    regime_info: dict,
    confidence: float,
    direction: str,
) -> tuple[float, bool, str | None]:
    """
    Apply regime-based confidence adjustment and blocking logic.

    Returns:
        (adjusted_confidence: float, blocked: bool, block_reason: str | None)

    VOLATILE → blocked=True (signal suppressed)
    RANGING  → confidence -5 (proceed with caution)
    TRENDING → confidence +5 (momentum favors follow-through)
    BREAKOUT → confidence +3 (early momentum entry)
    """
    regime = regime_info.get("regime", "UNKNOWN")
    adx    = regime_info.get("adx", 0)
    atr_r  = regime_info.get("atr_ratio", 1)

    if regime == "VOLATILE":
        reason = (
            f"⚡ VOLATILE market blocked — ATR={atr_r:.1f}× avg "
            f"(ADX={adx:.0f}). Signal suppressed."
        )
        return confidence, True, reason

    adj = _REGIME_ADJUSTMENTS.get(regime, 0.0)
    adjusted = round(confidence + adj, 1)

    if regime == "RANGING" and adj < 0:
        reason = f"📊 RANGING market — confidence penalised {adj:+.0f}pts (ADX={adx:.0f})"
    elif regime == "TRENDING" and adj > 0:
        reason = f"📈 TRENDING regime — confidence boosted {adj:+.0f}pts (ADX={adx:.0f})"
    elif regime == "BREAKOUT":
        reason = f"🚀 BREAKOUT detected — confidence boosted {adj:+.0f}pts"
    else:
        reason = None

    return adjusted, False, reason
