"""
Smart Money Concepts (SMC) indicators.
All functions take a DataFrame with columns: time, open, high, low, close, volume
All functions return a pd.Series aligned to df.index.
"""
import numpy as np
import pandas as pd


def detect_order_blocks(df: pd.DataFrame, lookback: int = 3) -> pd.Series:
    """
    Order Block: Last candle of opposite colour before a strong impulse move.
    Returns: 'bullish_ob', 'bearish_ob', or 'none'
    Bullish OB  = bearish candle immediately before price breaks significantly higher.
    Bearish OB  = bullish candle immediately before price breaks significantly lower.
    """
    result = ['none'] * len(df)
    bodies = (df['close'] - df['open']).values
    highs  = df['high'].values
    lows   = df['low'].values
    closes = df['close'].values

    for i in range(lookback, len(df) - 1):
        # Bearish candle at i-1, strong bullish move at i (close > high of i-2)
        if bodies[i - 1] < 0 and bodies[i] > 0:
            move = closes[i] - highs[i - 2] if i >= 2 else closes[i] - df['open'].values[i]
            if move > abs(bodies[i - 1]) * 1.5:
                result[i] = 'bullish_ob'

        # Bullish candle at i-1, strong bearish move at i (close < low of i-2)
        if bodies[i - 1] > 0 and bodies[i] < 0:
            move = lows[i - 2] - closes[i] if i >= 2 else df['open'].values[i] - closes[i]
            if move > abs(bodies[i - 1]) * 1.5:
                result[i] = 'bearish_ob'

    return pd.Series(result, index=df.index)


def detect_bos(df: pd.DataFrame, lookback: int = 14) -> pd.Series:
    """
    Break of Structure.
    Returns: 1 (bullish BOS), -1 (bearish BOS), 0 (none).
    A BOS occurs when price closes beyond the prior swing high/low.
    """
    result = np.zeros(len(df), dtype=int)
    highs  = df['high'].values
    lows   = df['low'].values
    closes = df['close'].values

    for i in range(lookback, len(df)):
        prev_high = highs[i - lookback: i].max()
        prev_low  = lows[i - lookback: i].min()
        if closes[i] > prev_high:
            result[i] = 1
        elif closes[i] < prev_low:
            result[i] = -1

    return pd.Series(result, index=df.index)


def detect_choch(df: pd.DataFrame, lookback: int = 14) -> pd.Series:
    """
    Change of Character (CHoCH): BOS that contradicts the prevailing trend.
    Prevailing trend determined by the prior BOS direction.
    Returns: 1 (bullish CHoCH = reversal to upside), -1 (bearish CHoCH), 0 (none).
    """
    bos = detect_bos(df, lookback)
    result = np.zeros(len(df), dtype=int)
    prev_bos = 0

    for i in range(len(df)):
        current_bos = bos.iloc[i]
        if current_bos != 0:
            if prev_bos != 0 and current_bos != prev_bos:
                result[i] = current_bos   # CHoCH = reversal
            prev_bos = current_bos

    return pd.Series(result, index=df.index)


def detect_liquidity_sweep(df: pd.DataFrame, lookback: int = 20) -> pd.Series:
    """
    Liquidity Sweep (Stop Hunt): Wick beyond prior swing high/low, closes back inside.
    Returns: 1 (bullish sweep — swept lows, expects rally),
            -1 (bearish sweep — swept highs, expects drop),
             0 (none).
    """
    result = np.zeros(len(df), dtype=int)
    highs  = df['high'].values
    lows   = df['low'].values
    opens_ = df['open'].values
    closes = df['close'].values

    for i in range(lookback, len(df)):
        prev_high = highs[i - lookback: i].max()
        prev_low  = lows[i - lookback: i].min()
        # Bullish sweep: wick below prior low, body closes above
        if lows[i] < prev_low and closes[i] > prev_low:
            result[i] = 1
        # Bearish sweep: wick above prior high, body closes below
        elif highs[i] > prev_high and closes[i] < prev_high:
            result[i] = -1

    return pd.Series(result, index=df.index)


def detect_premium_discount(df: pd.DataFrame, lookback: int = 50) -> pd.Series:
    """
    Premium / Discount zone.
    Returns: 'premium' (above midpoint of range = potential SHORT),
             'discount' (below midpoint = potential LONG),
             'equilibrium' (within 10% of midpoint).
    """
    highs  = df['high'].values
    lows   = df['low'].values
    closes = df['close'].values
    result = ['equilibrium'] * len(df)

    for i in range(lookback, len(df)):
        rng_high = highs[i - lookback: i].max()
        rng_low  = lows[i - lookback: i].min()
        midpoint = (rng_high + rng_low) / 2
        eq_band  = (rng_high - rng_low) * 0.1
        if closes[i] > midpoint + eq_band:
            result[i] = 'premium'
        elif closes[i] < midpoint - eq_band:
            result[i] = 'discount'

    return pd.Series(result, index=df.index)
