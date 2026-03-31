"""
crypto_engine.py — Real-time multi-indicator signal qualification engine.

Flow:
  1. Fetch live OHLCV from Binance (200 candles, configurable interval)
  2. Run all 9 indicator modules
  3. Score bullish / bearish evidence (0-100)
  4. Derive direction, entry, SL, TP1/TP2/TP3, R:R
  5. Return a fully qualified signal dict

Indicator weights (total = 100):
  MA stack alignment       12 pts
  RSI zone + divergence    12 pts
  MACD cross + histogram   15 pts
  Bollinger position       10 pts
  FVG detection             8 pts
  SMC (OB + BOS + CHoCH)  18 pts
  Fibonacci confluence      8 pts
  Support & Resistance      8 pts
  Price Action patterns     9 pts
  ─────────────────────────────
  Total                   100 pts

Signal fires when winning_side >= CONFIDENCE_THRESHOLD (default 60).
"""

from __future__ import annotations

import pandas as pd
from datetime import datetime, timezone

import numpy as np

from .data_providers.binance_realtime import get_klines, get_ticker
from .indicators.all_indicators import run_all


def _jsonify(obj):
    """Recursively convert numpy scalars / bools to Python-native types."""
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
    if isinstance(obj, float) and (obj != obj):   # NaN guard
        return None
    return obj


# ── Configuration ──────────────────────────────────────────────────────────────

CONFIDENCE_THRESHOLD = 60    # minimum score to generate a signal
DEFAULT_INTERVAL     = "1h"
DEFAULT_LIMIT        = 200   # candles to fetch

# Risk parameters
SL_ATR_MULT   = 1.5          # SL = entry ± ATR * multiplier
TP1_RR        = 1.5          # TP1 at 1.5:1
TP2_RR        = 2.5          # TP2 at 2.5:1
TP3_RR        = 4.0          # TP3 at 4.0:1


# ── Helpers ────────────────────────────────────────────────────────────────────

def _candles_to_df(candles: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(candles)
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = df[col].astype(float)
    return df.reset_index(drop=True)


def _atr(df: pd.DataFrame, period: int = 14) -> float:
    """Average True Range."""
    high  = df["high"]
    low   = df["low"]
    close = df["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low  - close.shift()).abs(),
    ], axis=1).max(axis=1)
    return float(tr.rolling(period).mean().iloc[-1])


# ── Scoring Engine ─────────────────────────────────────────────────────────────

def _score(indicators: dict) -> tuple[float, float, dict]:
    """
    Returns (bull_score, bear_score, breakdown_dict).
    Each component adds to either bull or bear score.
    """
    bull = 0.0
    bear = 0.0
    breakdown: dict[str, dict] = {}

    # ── 1. MA Stack (12 pts) ──────────────────────────────────────────────────
    ma = indicators["ma"]
    if ma["bullish_stack"]:
        bull += 12
        breakdown["ma"] = {"signal": "bullish_stack", "pts": +12}
    elif ma["bearish_stack"]:
        bear += 12
        breakdown["ma"] = {"signal": "bearish_stack", "pts": -12}
    elif ma["bias"] == "bullish":
        bull += 6
        breakdown["ma"] = {"signal": "bullish_bias", "pts": +6}
    elif ma["bias"] == "bearish":
        bear += 6
        breakdown["ma"] = {"signal": "bearish_bias", "pts": -6}
    else:
        breakdown["ma"] = {"signal": "mixed", "pts": 0}

    if ma["golden_cross"]:
        bull += 4
        breakdown["ma"]["golden_cross"] = +4
    if ma["death_cross"]:
        bear += 4
        breakdown["ma"]["death_cross"] = -4

    # ── 2. RSI (12 pts) ───────────────────────────────────────────────────────
    rsi = indicators["rsi"]
    rsi_pts = 0
    rsi_signal = rsi["zone"]
    if rsi["zone"] == "oversold":
        bull += 12; rsi_pts = 12
    elif rsi["zone"] == "overbought":
        bear += 12; rsi_pts = -12
    elif rsi["zone"] == "bullish_momentum":
        bull += 6; rsi_pts = 6
    elif rsi["zone"] == "bearish_momentum":
        bear += 6; rsi_pts = -6

    if rsi["divergence"] == "bullish_divergence":
        bull += 4; rsi_signal += "+bull_div"
    elif rsi["divergence"] == "bearish_divergence":
        bear += 4; rsi_signal += "+bear_div"

    breakdown["rsi"] = {"signal": rsi_signal, "value": rsi["value"], "pts": rsi_pts}

    # ── 3. MACD (15 pts) ─────────────────────────────────────────────────────
    macd = indicators["macd"]
    macd_pts = 0
    if macd["cross"] == "bullish_cross":
        bull += 15; macd_pts = 15
    elif macd["cross"] == "bearish_cross":
        bear += 15; macd_pts = -15
    elif macd["bias"] == "bullish" and macd["histogram_expanding"]:
        bull += 8; macd_pts = 8
    elif macd["bias"] == "bearish" and macd["histogram_expanding"]:
        bear += 8; macd_pts = -8
    elif macd["bias"] == "bullish":
        bull += 4; macd_pts = 4
    elif macd["bias"] == "bearish":
        bear += 4; macd_pts = -4

    if macd["above_zero"] and macd_pts > 0:
        bull += 3; macd_pts += 3
    elif not macd["above_zero"] and macd_pts < 0:
        bear += 3

    breakdown["macd"] = {"signal": macd["cross"] or macd["bias"], "pts": macd_pts}

    # ── 4. Bollinger Bands (10 pts) ───────────────────────────────────────────
    bb = indicators["bollinger"]
    bb_pts = 0
    if bb["position"] == "below_lower":
        bull += 10; bb_pts = 10
    elif bb["position"] == "above_upper":
        bear += 10; bb_pts = -10
    elif bb["position"] == "near_lower":
        bull += 6; bb_pts = 6
    elif bb["position"] == "near_upper":
        bear += 6; bb_pts = -6

    if bb["squeeze"]:
        # Squeeze breakout amplifies current direction
        if bb_pts > 0: bull += 3
        elif bb_pts < 0: bear += 3
        bb_pts = bb_pts + (3 if bb_pts > 0 else -3) if bb_pts != 0 else 0

    breakdown["bollinger"] = {"signal": bb["position"], "pct_b": bb["pct_b"], "pts": bb_pts}

    # ── 5. FVG (8 pts) ───────────────────────────────────────────────────────
    fvg = indicators["fvg"]
    fvg_pts = 0
    if fvg["type"] == "bullish" and not fvg.get("filled"):
        bull += 8; fvg_pts = 8
    elif fvg["type"] == "bearish" and not fvg.get("filled"):
        bear += 8; fvg_pts = -8

    breakdown["fvg"] = {"signal": fvg["type"], "filled": fvg.get("filled"), "pts": fvg_pts}

    # ── 6. SMC (18 pts) ──────────────────────────────────────────────────────
    smc = indicators["smc"]
    smc_pts = 0

    # Order Block
    if smc["order_block"] == "bullish_ob":
        bull += 6; smc_pts += 6
    elif smc["order_block"] == "bearish_ob":
        bear += 6; smc_pts -= 6

    # BOS
    if smc["bos"] == 1:
        bull += 5; smc_pts += 5
    elif smc["bos"] == -1:
        bear += 5; smc_pts -= 5

    # CHoCH (reversal — weaker signal, partial pts)
    if smc["choch"] == 1:
        bull += 4; smc_pts += 4
    elif smc["choch"] == -1:
        bear += 4; smc_pts -= 4

    # Liquidity sweep
    if smc["liquidity_sweep"] == 1:
        bull += 3; smc_pts += 3
    elif smc["liquidity_sweep"] == -1:
        bear += 3; smc_pts -= 3

    # Premium / Discount zone
    if smc["zone"] == "discount":
        bull += 2; smc_pts += 2
    elif smc["zone"] == "premium":
        bear += 2; smc_pts -= 2

    breakdown["smc"] = {"ob": smc["order_block"], "bos": smc["bos"],
                        "choch": smc["choch"], "zone": smc["zone"], "pts": smc_pts}

    # ── 7. Fibonacci (8 pts) ─────────────────────────────────────────────────
    fib = indicators["fibonacci"]
    fib_pts = 0
    if fib["confluence"]:
        # Direction from candle + MA bias
        if indicators["candle_bias"] == "bullish":
            bull += 8; fib_pts = 8
        else:
            bear += 8; fib_pts = -8

    breakdown["fibonacci"] = {"confluence": fib["confluence"], "pts": fib_pts}

    # ── 8. Support & Resistance (8 pts) ──────────────────────────────────────
    sr = indicators["sr"]
    sr_pts = 0
    if sr["near_key"]:
        # Near S/R + candle direction → confirm
        if indicators["candle_bias"] == "bullish":
            bull += 8; sr_pts = 8
        else:
            bear += 8; sr_pts = -8

    breakdown["sr"] = {"near_level": sr["near_key"], "levels_count": len(sr["levels"]), "pts": sr_pts}

    # ── 9. Price Action (9 pts) ───────────────────────────────────────────────
    pa = indicators["price_action"]
    pa_pts = 0
    if pa["engulfing"] == 1:
        bull += 9; pa_pts = 9
    elif pa["engulfing"] == -1:
        bear += 9; pa_pts = -9
    elif pa["pin_bar"] == 1:
        bull += 7; pa_pts = 7
    elif pa["pin_bar"] == -1:
        bear += 7; pa_pts = -7
    elif pa["inside_bar"] == 1:
        bull += 4; pa_pts = 4
    elif pa["inside_bar"] == -1:
        bear += 4; pa_pts = -4

    if pa["doji"] and pa_pts == 0:
        # Doji alone is indecision — small boost to prevailing trend
        if indicators["ma"]["bias"] == "bullish":
            bull += 2; pa_pts = 2
        elif indicators["ma"]["bias"] == "bearish":
            bear += 2; pa_pts = -2

    breakdown["price_action"] = {"pattern": _pa_label(pa), "pts": pa_pts}

    # Volume confirmation bonus (up to +5 anywhere, not in total)
    vol = indicators["volume"]
    vol_boost = 0
    if vol["spike"]:
        if vol["bullish_candle"] and bull > bear:
            bull += 5; vol_boost = 5
        elif not vol["bullish_candle"] and bear > bull:
            bear += 5; vol_boost = -5
    breakdown["volume"] = {"spike": vol["spike"], "ratio": vol["ratio"], "pts": vol_boost}

    return bull, bear, breakdown


def _pa_label(pa: dict) -> str:
    if pa["engulfing"] == 1:  return "bullish_engulfing"
    if pa["engulfing"] == -1: return "bearish_engulfing"
    if pa["pin_bar"] == 1:    return "hammer"
    if pa["pin_bar"] == -1:   return "shooting_star"
    if pa["inside_bar"] != 0: return "inside_bar"
    if pa["doji"]:            return "doji"
    return "none"


# ── Signal Builder ─────────────────────────────────────────────────────────────

def _build_signal(
    symbol: str,
    interval: str,
    price: float,
    direction: str,
    confidence: float,
    atr: float,
    indicators: dict,
    breakdown: dict,
    ticker: dict,
) -> dict:
    # Stop loss
    if direction == "BUY":
        sl    = round(price - atr * SL_ATR_MULT, 6)
        tp1   = round(price + atr * SL_ATR_MULT * TP1_RR, 6)
        tp2   = round(price + atr * SL_ATR_MULT * TP2_RR, 6)
        tp3   = round(price + atr * SL_ATR_MULT * TP3_RR, 6)
    else:
        sl    = round(price + atr * SL_ATR_MULT, 6)
        tp1   = round(price - atr * SL_ATR_MULT * TP1_RR, 6)
        tp2   = round(price - atr * SL_ATR_MULT * TP2_RR, 6)
        tp3   = round(price - atr * SL_ATR_MULT * TP3_RR, 6)

    risk   = abs(price - sl)
    rr1    = round(abs(tp1 - price) / risk, 2) if risk else 0

    fib    = indicators["fibonacci"]
    sr     = indicators["sr"]

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "symbol":        symbol.upper(),
        "interval":      interval,
        "direction":     direction,
        "entry_price":   round(price, 6),
        "stop_loss":     sl,
        "take_profit_1": tp1,
        "take_profit_2": tp2,
        "take_profit_3": tp3,
        "risk_reward":   rr1,
        "confidence":    round(confidence, 1),
        "atr":           round(atr, 6),

        # Market context
        "price_change_24h": ticker.get("change_pct"),
        "high_24h":          ticker.get("high_24h"),
        "low_24h":           ticker.get("low_24h"),

        # Key levels
        "fib_swing_high": fib["swing_high"],
        "fib_swing_low":  fib["swing_low"],
        "sr_levels":      sr["levels"][-5:] if sr["levels"] else [],

        # Indicators snapshot
        "indicators": {
            "rsi":              indicators["rsi"],
            "macd":             indicators["macd"],
            "bollinger":        indicators["bollinger"],
            "ma_bias":          indicators["ma"]["bias"],
            "ema9":             indicators["ma"]["ema9"],
            "ema21":            indicators["ma"]["ema21"],
            "ema50":            indicators["ma"]["ema50"],
            "ema200":           indicators["ma"]["ema200"],
            "fvg":              indicators["fvg"],
            "smc_zone":         indicators["smc"]["zone"],
            "smc_ob":           indicators["smc"]["order_block"],
            "smc_bos":          indicators["smc"]["bos"],
            "fib_confluence":   indicators["fibonacci"]["confluence"],
            "near_sr":          indicators["sr"]["near_key"],
            "price_action":     indicators["price_action"],
            "volume":           indicators["volume"],
        },

        # Scoring breakdown
        "score_breakdown": breakdown,
    }


# ── Main Entry Point ───────────────────────────────────────────────────────────

def analyze(
    symbol: str,
    interval: str = DEFAULT_INTERVAL,
    limit: int = DEFAULT_LIMIT,
    min_confidence: float = CONFIDENCE_THRESHOLD,
) -> dict:
    """
    Fetch live data and return a fully qualified signal dict.

    Returns:
      {signal: {...}, fired: True}  if confidence >= min_confidence
      {signal: None, fired: False, reason: "...", analysis: {...}} otherwise
    """
    # 1. Fetch data
    candles = get_klines(symbol, interval=interval, limit=limit)
    if len(candles) < 50:
        return {"fired": False, "reason": f"insufficient data ({len(candles)} candles)"}

    ticker = get_ticker(symbol)
    price  = ticker["price"]

    # 2. Build DataFrame
    df = _candles_to_df(candles)

    # 3. Run all indicators
    indicators = run_all(df)

    # 4. Score
    bull_score, bear_score, breakdown = _score(indicators)

    # Normalise to 0-100 cap
    MAX_POSSIBLE = 115.0   # approximate max with all bonuses
    bull_conf = min(round(bull_score / MAX_POSSIBLE * 100, 1), 100.0)
    bear_conf = min(round(bear_score / MAX_POSSIBLE * 100, 1), 100.0)

    if bull_score > bear_score:
        direction  = "BUY"
        confidence = bull_conf
        raw_score  = bull_score
    else:
        direction  = "SELL"
        confidence = bear_conf
        raw_score  = bear_score

    # 5. ATR for SL/TP
    atr = _atr(df)

    # 6. Analysis summary (always returned for dashboard)
    analysis = {
        "symbol":     symbol.upper(),
        "price":      price,
        "interval":   interval,
        "bull_score": bull_score,
        "bear_score": bear_score,
        "bull_conf":  bull_conf,
        "bear_conf":  bear_conf,
        "direction":  direction,
        "confidence": confidence,
        "breakdown":  breakdown,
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
    }

    # 7. Fire or not
    if confidence < min_confidence:
        return _jsonify({
            "fired": False,
            "reason": f"confidence {confidence:.1f}% below threshold {min_confidence}% (direction: {direction})",
            "analysis": analysis,
        })

    signal = _build_signal(
        symbol=symbol, interval=interval, price=price,
        direction=direction, confidence=confidence,
        atr=atr, indicators=indicators,
        breakdown=breakdown, ticker=ticker,
    )

    return _jsonify({"fired": True, "signal": signal, "analysis": analysis})
