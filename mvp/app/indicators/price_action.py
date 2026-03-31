"""
Price action pattern detection.
All functions return pd.Series: 1 (bullish), -1 (bearish), 0 (neutral).
"""
import numpy as np
import pandas as pd


def detect_engulfing(df: pd.DataFrame) -> pd.Series:
    """
    Bullish Engulfing: Prior bearish candle body fully engulfed by current bullish candle.
    Bearish Engulfing: Prior bullish candle body fully engulfed by current bearish candle.
    """
    result = np.zeros(len(df), dtype=int)
    opens_  = df['open'].values
    closes  = df['close'].values

    for i in range(1, len(df)):
        prev_open, prev_close = opens_[i-1], closes[i-1]
        curr_open, curr_close = opens_[i],   closes[i]
        prev_body = abs(prev_close - prev_open)
        curr_body = abs(curr_close - curr_open)

        # Bullish engulfing
        if (prev_close < prev_open and curr_close > curr_open
                and curr_open  <= prev_close
                and curr_close >= prev_open
                and curr_body  > prev_body * 0.9):
            result[i] = 1

        # Bearish engulfing
        elif (prev_close > prev_open and curr_close < curr_open
                and curr_open  >= prev_close
                and curr_close <= prev_open
                and curr_body  > prev_body * 0.9):
            result[i] = -1

    return pd.Series(result, index=df.index)


def detect_pin_bar(df: pd.DataFrame, wick_ratio: float = 0.6) -> pd.Series:
    """
    Pin bar (hammer / shooting star):
      - Body is <= 33% of total candle range
      - One wick is >= wick_ratio of total range
    Bullish pin bar (hammer): long lower wick — rejection of lower prices.
    Bearish pin bar (shooting star): long upper wick — rejection of higher prices.
    """
    result = np.zeros(len(df), dtype=int)
    opens_  = df['open'].values
    closes  = df['close'].values
    highs   = df['high'].values
    lows    = df['low'].values

    for i in range(len(df)):
        total = highs[i] - lows[i]
        if total == 0:
            continue
        body       = abs(closes[i] - opens_[i])
        upper_wick = highs[i]  - max(opens_[i], closes[i])
        lower_wick = min(opens_[i], closes[i]) - lows[i]

        if body / total > 0.33:
            continue   # body too large to be a pin bar

        if lower_wick / total >= wick_ratio:
            result[i] = 1    # bullish hammer
        elif upper_wick / total >= wick_ratio:
            result[i] = -1   # bearish shooting star

    return pd.Series(result, index=df.index)


def detect_inside_bar(df: pd.DataFrame) -> pd.Series:
    """
    Inside Bar: Current candle high/low completely within prior candle's range.
    Returns 1 (bullish context — prior was bullish) or -1 (bearish context).
    """
    result = np.zeros(len(df), dtype=int)
    highs  = df['high'].values
    lows   = df['low'].values
    closes = df['close'].values

    for i in range(1, len(df)):
        if highs[i] < highs[i-1] and lows[i] > lows[i-1]:
            # Prior candle direction determines bias
            result[i] = 1 if closes[i-1] > df['open'].values[i-1] else -1

    return pd.Series(result, index=df.index)


def detect_doji(df: pd.DataFrame, body_threshold: float = 0.1) -> pd.Series:
    """
    Doji: Open and close are almost equal — indecision / potential reversal.
    Returns 1 if found (direction-neutral — context determines bias).
    """
    result = np.zeros(len(df), dtype=int)
    opens_  = df['open'].values
    closes  = df['close'].values
    highs   = df['high'].values
    lows    = df['low'].values

    for i in range(len(df)):
        total = highs[i] - lows[i]
        if total == 0:
            continue
        body = abs(closes[i] - opens_[i])
        if body / total <= body_threshold:
            result[i] = 1

    return pd.Series(result, index=df.index)
