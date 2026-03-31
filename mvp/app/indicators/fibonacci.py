"""
Fibonacci retracement and Support & Resistance level detection.
"""
import numpy as np
import pandas as pd
from typing import NamedTuple


FIB_RATIOS = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.272, 1.618]
KEY_FIBS   = [0.382, 0.5, 0.618, 0.786]          # most respected levels


class SwingPoints(NamedTuple):
    swing_high: float
    swing_low: float
    fib_levels: dict                               # ratio → price


def find_swing_points(df: pd.DataFrame, lookback: int = 50) -> SwingPoints:
    """Find the most recent significant swing high and low within lookback bars."""
    window = df.tail(lookback)
    swing_high = float(window['high'].max())
    swing_low  = float(window['low'].min())
    diff = swing_high - swing_low
    levels = {r: round(swing_high - r * diff, 5) for r in FIB_RATIOS}
    return SwingPoints(swing_high, swing_low, levels)


def detect_fib_confluence(df: pd.DataFrame, tolerance: float = 0.003,
                          lookback: int = 50) -> pd.Series:
    """
    Returns True where close price is within `tolerance` % of a key Fibonacci level.
    tolerance=0.003 = 0.3% proximity check.
    """
    swings = find_swing_points(df, lookback)
    key_prices = [swings.fib_levels[r] for r in KEY_FIBS]
    closes = df['close'].values
    result = np.zeros(len(df), dtype=bool)

    for i in range(len(df)):
        price = closes[i]
        result[i] = any(
            abs(price - level) / level < tolerance
            for level in key_prices
            if level > 0
        )

    return pd.Series(result, index=df.index)


def detect_sr_levels(df: pd.DataFrame, lookback: int = 60,
                     min_touches: int = 2, tolerance: float = 0.002) -> list[float]:
    """
    Identify horizontal S&R levels by finding swing highs/lows with multiple touches.
    Returns a sorted list of price levels.
    """
    if len(df) < 5:
        return []

    window = df.tail(lookback)
    highs  = window['high'].values
    lows   = window['low'].values
    candidates: list[float] = []

    # Collect local extrema (need 2 bars on each side)
    for i in range(2, len(window) - 2):
        if highs[i] >= highs[i-1] and highs[i] >= highs[i+1] and \
           highs[i] >= highs[i-2] and highs[i] >= highs[i+2]:
            candidates.append(float(highs[i]))
        if lows[i] <= lows[i-1] and lows[i] <= lows[i+1] and \
           lows[i] <= lows[i-2] and lows[i] <= lows[i+2]:
            candidates.append(float(lows[i]))

    if not candidates:
        return []

    # Cluster nearby levels
    candidates.sort()
    clustered: list[float] = []
    for price in candidates:
        if not clustered or abs(price - clustered[-1]) / price > tolerance:
            clustered.append(price)
        else:
            # Average with existing cluster representative
            clustered[-1] = (clustered[-1] + price) / 2

    return sorted(clustered)


def detect_near_sr(df: pd.DataFrame, lookback: int = 60,
                   tolerance: float = 0.002) -> pd.Series:
    """
    Returns True where close is within `tolerance` % of a key S&R level.
    """
    levels = detect_sr_levels(df, lookback, tolerance=tolerance)
    closes = df['close'].values
    result = np.zeros(len(df), dtype=bool)

    for i in range(len(df)):
        price = closes[i]
        result[i] = any(
            abs(price - lvl) / lvl < tolerance
            for lvl in levels
            if lvl > 0
        )

    return pd.Series(result, index=df.index)
