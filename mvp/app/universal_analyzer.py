"""
universal_analyzer.py — Multi-asset analysis router.

Routes each symbol to the correct data provider + indicator stack,
then NORMALISES the output to EXACTLY the same dict format that
crypto_engine.analyze() returns.  This means the existing scanner
quality gates, LLM consensus calls, and signal dispatch all work
unchanged for every asset class.

Decision tree
─────────────
  symbol in asset_registry AND provider == "binance"
      → use crypto_engine.analyze()   (Binance REST, all 9 indicators)
  symbol in asset_registry AND provider == "yfinance"
      → fetch via yfinance, run indicators/all_indicators.run_all(),
        score with same 9-indicator stack from crypto_engine._score()
  symbol NOT in registry
      → attempt Binance (crypto default), fall back to yfinance

Output dict (always):
  {
    "fired": bool,
    "reason": str | None,           # only if fired=False
    "analysis": {
        "symbol", "price", "interval",
        "bull_score", "bear_score", "bull_conf", "bear_conf",
        "direction", "confidence",
        "breakdown", "indicators_snapshot",
        "asset_class",              # NEW — "crypto"|"forex"|"stock"|"commodity"|"index"
    },
    "signal": {                     # only if fired=True
        "entry_price", "stop_loss",
        "take_profit_1", "take_profit_2", "take_profit_3",
        "confidence", "risk_reward", ...
    }
  }
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .asset_registry import get_asset, resolve_asset_class, yf_ticker

log = logging.getLogger("baye.universal")

# Risk params (match crypto_engine.py)
SL_ATR_MULT = 1.5
TP1_RR      = 1.5
TP2_RR      = 2.5
TP3_RR      = 4.0
MAX_POSSIBLE = 115.0


# ── ATR ───────────────────────────────────────────────────────────────────────

def _atr(df: pd.DataFrame, period: int = 14) -> float:
    high  = df["high"]
    low   = df["low"]
    close = df["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low  - close.shift()).abs(),
    ], axis=1).max(axis=1)
    val = tr.rolling(period).mean().iloc[-1]
    return float(val) if not np.isnan(val) else float((high - low).mean())


def _jsonify(obj):
    if isinstance(obj, dict):
        return {k: _jsonify(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonify(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, float) and (obj != obj):
        return None
    return obj


# ── yfinance data fetch ───────────────────────────────────────────────────────

def _fetch_yfinance(symbol: str, interval: str = "1h", limit: int = 200) -> pd.DataFrame | None:
    """
    Fetch OHLCV from yfinance for any symbol in TICKER_MAP.
    Returns a clean DataFrame with columns: open, high, low, close, volume
    """
    try:
        from .data_providers.yfinance_provider import YFinanceProvider, TICKER_MAP

        # Resolve yfinance ticker
        asset_cfg = get_asset(symbol)
        if asset_cfg and asset_cfg.get("yf_symbol"):
            yf_sym = asset_cfg["yf_symbol"]
        elif symbol.upper() in TICKER_MAP:
            yf_sym = TICKER_MAP[symbol.upper()]
        else:
            yf_sym = symbol

        provider = YFinanceProvider()

        # Temporarily patch TICKER_MAP entry if symbol not natively mapped
        if symbol.upper() not in TICKER_MAP:
            from .data_providers import yfinance_provider as _yfm
            _yfm.TICKER_MAP[symbol.upper()] = yf_sym

        df = provider.latest_ohlc(symbol.upper(), timeframe=interval, lookback=limit)
        return df
    except Exception as exc:
        log.warning(f"[universal] yfinance fetch failed for {symbol}: {exc}")
        return None


# ── Scoring (imported from crypto_engine to avoid duplication) ────────────────

def _score_df(df: pd.DataFrame) -> tuple[float, float, dict]:
    """Run all indicators and return (bull_score, bear_score, breakdown)."""
    from .indicators.all_indicators import run_all
    from .crypto_engine import _score

    indicators = run_all(df)
    bull, bear, breakdown = _score(indicators)
    return bull, bear, breakdown, indicators


# ── Signal level calculation ──────────────────────────────────────────────────

def _calc_levels(price: float, direction: str, atr_val: float) -> dict:
    if direction == "BUY":
        sl  = round(price - atr_val * SL_ATR_MULT, 6)
        tp1 = round(price + atr_val * SL_ATR_MULT * TP1_RR, 6)
        tp2 = round(price + atr_val * SL_ATR_MULT * TP2_RR, 6)
        tp3 = round(price + atr_val * SL_ATR_MULT * TP3_RR, 6)
    else:
        sl  = round(price + atr_val * SL_ATR_MULT, 6)
        tp1 = round(price - atr_val * SL_ATR_MULT * TP1_RR, 6)
        tp2 = round(price - atr_val * SL_ATR_MULT * TP2_RR, 6)
        tp3 = round(price - atr_val * SL_ATR_MULT * TP3_RR, 6)
    risk = abs(price - sl)
    rr1  = round(abs(tp1 - price) / risk, 2) if risk else 0
    return {"stop_loss": sl, "take_profit_1": tp1, "take_profit_2": tp2,
            "take_profit_3": tp3, "risk_reward": rr1}


# ── Main entry ────────────────────────────────────────────────────────────────

def analyze(
    symbol: str,
    interval: str = "1h",
    limit: int = 200,
    min_confidence: float = 60.0,
) -> dict:
    """
    Universal analyze — works for any asset class.
    Returns the same dict structure as crypto_engine.analyze().
    """
    symbol_upper = symbol.upper()
    asset_class  = resolve_asset_class(symbol_upper)
    asset_cfg    = get_asset(symbol_upper)

    # ── Route to correct engine ───────────────────────────────────────────────
    provider = (asset_cfg.get("provider", "binance") if asset_cfg else "binance")

    if provider == "binance":
        # Use the existing crypto engine unchanged
        from .crypto_engine import analyze as _crypto_analyze
        result = _crypto_analyze(symbol_upper, interval=interval,
                                 limit=limit, min_confidence=min_confidence)
        # Inject asset_class into analysis dict
        if "analysis" in result and result["analysis"]:
            result["analysis"]["asset_class"] = asset_class
        if "signal" in result and result["signal"]:
            result["signal"]["asset_class"] = asset_class
        return result

    # ── yfinance path ─────────────────────────────────────────────────────────
    df = _fetch_yfinance(symbol_upper, interval=interval, limit=limit)

    if df is None or len(df) < 50:
        return {
            "fired":    False,
            "reason":   f"insufficient data for {symbol_upper} ({0 if df is None else len(df)} candles)",
            "analysis": {"symbol": symbol_upper, "asset_class": asset_class},
        }

    # Ensure correct column names
    df = df.rename(columns={"Open": "open", "High": "high",
                             "Low": "low", "Close": "close", "Volume": "volume"})
    df = df[["open", "high", "low", "close", "volume"]].dropna().reset_index(drop=True)

    if len(df) < 50:
        return {"fired": False, "reason": f"insufficient data after cleaning ({len(df)} rows)",
                "analysis": {"symbol": symbol_upper, "asset_class": asset_class}}

    try:
        bull_score, bear_score, breakdown, indicators = _score_df(df)
    except Exception as exc:
        log.warning(f"[universal] indicator error for {symbol_upper}: {exc}")
        return {"fired": False, "reason": f"indicator error: {exc}",
                "analysis": {"symbol": symbol_upper, "asset_class": asset_class}}

    # Normalise to 0-100
    bull_conf = min(round(bull_score / MAX_POSSIBLE * 100, 1), 100.0)
    bear_conf = min(round(bear_score / MAX_POSSIBLE * 100, 1), 100.0)

    if bull_score > bear_score:
        direction  = "BUY"
        confidence = bull_conf
    else:
        direction  = "SELL"
        confidence = bear_conf

    price   = float(df["close"].iloc[-1])
    atr_val = _atr(df)

    # Build analysis snapshot (matches crypto_engine format)
    analysis = _jsonify({
        "symbol":      symbol_upper,
        "price":       price,
        "interval":    interval,
        "bull_score":  bull_score,
        "bear_score":  bear_score,
        "bull_conf":   bull_conf,
        "bear_conf":   bear_conf,
        "direction":   direction,
        "confidence":  confidence,
        "asset_class": asset_class,
        "breakdown":   breakdown,
        "indicators_snapshot": {
            "rsi":        indicators["rsi"]["value"],
            "rsi_zone":   indicators["rsi"]["zone"],
            "macd_cross": indicators["macd"]["cross"],
            "macd_bias":  indicators["macd"]["bias"],
            "bb_position":indicators["bollinger"]["position"],
            "bb_pct_b":   indicators["bollinger"]["pct_b"],
            "ma_bias":    indicators["ma"]["bias"],
            "fvg_type":   indicators["fvg"]["type"],
            "smc_zone":   indicators["smc"]["zone"],
            "smc_ob":     indicators["smc"]["order_block"],
            "smc_bos":    indicators["smc"]["bos"],
            "fib_conf":   indicators["fibonacci"]["confluence"],
            "near_sr":    indicators["sr"]["near_key"],
            "pa_pattern": breakdown.get("price_action", {}).get("pattern"),
            "vol_spike":  indicators["volume"]["spike"],
        },
    })

    if confidence < min_confidence:
        return {
            "fired":    False,
            "reason":   f"confidence {confidence:.1f}% < threshold {min_confidence}%",
            "analysis": analysis,
            "_df":      df,
        }

    # Build signal (identical to crypto_engine._build_signal)
    levels = _calc_levels(price, direction, atr_val)
    signal = _jsonify({
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "symbol":        symbol_upper,
        "interval":      interval,
        "direction":     direction,
        "entry_price":   round(price, 6),
        "confidence":    round(confidence, 1),
        "atr":           round(atr_val, 6),
        "asset_class":   asset_class,
        **levels,
        # Market context — N/A for yfinance (no live ticker)
        "price_change_24h": None,
        "high_24h":          None,
        "low_24h":           None,
        # Levels
        "fib_swing_high": indicators["fibonacci"]["swing_high"],
        "fib_swing_low":  indicators["fibonacci"]["swing_low"],
        "sr_levels":      indicators["sr"]["levels"][-5:] if indicators["sr"]["levels"] else [],
        "indicators":     {},  # full indicators available in analysis
        "score_breakdown": breakdown,
    })

    return {"fired": True, "signal": signal, "analysis": analysis, "_df": df}
