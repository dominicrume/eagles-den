"""
scanner.py — Autonomous 24/7 market scanner.

Scans the full watchlist on a schedule:
  1. Technical analysis on every pair (fast, ~1s each).
  2. For signals with confidence > TECH_THRESHOLD, run 5-LLM consensus.
  3. If combined_confidence >= COMBINED_THRESHOLD, auto-broadcast to all subscribers.
  4. Deduplicates: same pair can't fire twice within COOLDOWN_MINUTES.

Run via APScheduler in main.py lifespan (every SCAN_INTERVAL_MINUTES).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger("baye.scanner")

# ── Watchlist ──────────────────────────────────────────────────────────────────

CRYPTO_WATCHLIST = [
    # Top-tier — highest liquidity
    "BTCUSDT", "ETHUSDT", "XRPUSDT", "BNBUSDT", "SOLUSDT",
    # Mid-tier — strong momentum assets
    "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "DOTUSDT", "MATICUSDT",
    "LINKUSDT", "LTCUSDT", "UNIUSDT", "ATOMUSDT", "NEARUSDT",
    # High-volatility — bigger swings, better signals
    "INJUSDT", "SUIUSDT", "ARBUSDT", "OPUSDT", "APTUSDT",
]

TIMEFRAMES = ["1h", "4h"]          # scan both timeframes for each pair

SCAN_INTERVAL_MINUTES = 15         # run scanner every 15 min
TECH_THRESHOLD        = 22.0       # min tech confidence to proceed to LLM
BULL_BEAR_RATIO       = 1.8        # winner/loser score dominance required (raised from 1.6)
COMBINED_THRESHOLD    = 68.0       # min combined confidence to broadcast (raised from 60)
LLM_AGREEMENT_MIN     = 60        # % of active LLMs that must agree (e.g. 3/5 = 60%)
RSI_OVERBOUGHT        = 72        # don't BUY when RSI above this (avoid chasing tops)
RSI_OVERSOLD          = 28        # don't SELL when RSI below this (avoid shorting bottoms)
MIN_WIN_PROB          = 0.52       # ML model must predict >52% win probability
COOLDOWN_MINUTES      = 120        # same pair can't fire within this window (raised from 90)

# In-memory cooldown tracker: {pair_tf: last_fire_utc}
_last_fired: dict[str, datetime] = {}


# ── Core scan logic ────────────────────────────────────────────────────────────

def _is_on_cooldown(pair: str, tf: str) -> bool:
    key = f"{pair}_{tf}"
    last = _last_fired.get(key)
    if last is None:
        return False
    return (datetime.now(timezone.utc) - last) < timedelta(minutes=COOLDOWN_MINUTES)


def _mark_fired(pair: str, tf: str):
    _last_fired[f"{pair}_{tf}"] = datetime.now(timezone.utc)


def _build_signal_payload(
    symbol: str,
    interval: str,
    tech: dict,
    llm_result: dict,
    combined_direction: str,
    combined_conf: float,
) -> dict:
    """Build the broadcast signal dict from analysis results."""
    analysis = tech.get("analysis", {})
    sig      = tech.get("signal", {})
    price    = float(analysis.get("price") or 0)

    entry  = float(sig.get("entry_price") or price)
    sl     = float(sig.get("stop_loss") or price * (0.95 if combined_direction == "BUY" else 1.05))
    tp1    = sig.get("take_profit_1")
    tp2    = sig.get("take_profit_2")
    tp3    = sig.get("take_profit_3")

    # Fallback TP calculation if signal lacks levels
    if not tp1:
        if combined_direction == "BUY":
            tp1 = entry * 1.02
            tp2 = entry * 1.035
            tp3 = entry * 1.055
        else:
            tp1 = entry * 0.98
            tp2 = entry * 0.965
            tp3 = entry * 0.945

    # Build notes from LLM summaries
    consensus = llm_result.get("consensus", {})
    agreement = consensus.get("agreement", 0)
    active    = consensus.get("active_models", 0)
    model_votes = consensus.get("model_votes", [])
    llm_summary = "; ".join(
        r.get("summary", "")[:100] for r in llm_result.get("individual", {}).values()
        if not r.get("error") and not r.get("skipped") and r.get("summary")
    )[:300]

    indicators = analysis.get("indicators_snapshot", {})
    # Pull regime + calendar context if available
    regime_tag = consensus.get("regime", "")
    catalyst   = consensus.get("catalyst", "")
    risk_level = consensus.get("risk_level", "")
    notes = (
        f"Auto-scan {interval} | {active} LLMs agree ({agreement}%) | "
        f"RSI={indicators.get('rsi','?')} MA={indicators.get('ma_bias','?')} "
        f"Regime={regime_tag} Risk={risk_level} | "
        f"Catalyst: {catalyst[:80] if catalyst else 'n/a'} | {llm_summary}"
    )

    return {
        "symbol":        symbol,
        "direction":     combined_direction,
        "entry_price":   round(entry, 6),
        "stop_loss":     round(float(sl), 6),
        "take_profit_1": round(float(tp1), 6) if tp1 else None,
        "take_profit_2": round(float(tp2), 6) if tp2 else None,
        "take_profit_3": round(float(tp3), 6) if tp3 else None,
        "confidence":    combined_conf,
        "interval":      interval,
        "notes":         notes,
    }


def scan_once(run_llm: bool = True) -> list[dict]:
    """
    Run one full scan cycle across the watchlist.
    Returns list of fired signal dicts (may be empty).

    run_llm=True: runs LLM consensus for high-conf technicals.
    run_llm=False: broadcast based on tech confidence alone (faster, less accurate).
    """
    from .crypto_engine import analyze as crypto_analyze
    from .llm_consensus import run_consensus
    from .ml_trainer import predict_win_prob
    from .signal_dispatch import (
        create_broadcast_signal, queue_signal_for_all_subscribers,
    )
    from .notifiers import dispatch

    fired_signals = []

    for symbol in CRYPTO_WATCHLIST:
        for interval in TIMEFRAMES:
            if _is_on_cooldown(symbol, interval):
                continue

            # ── Step 1: Technical analysis ─────────────────────────────────────
            try:
                tech = crypto_analyze(symbol, interval, limit=200, min_confidence=0)
            except Exception as exc:
                logger.warning(f"[scanner] tech fail {symbol}/{interval}: {exc}")
                continue

            analysis  = tech.get("analysis", {})
            tech_conf = float(analysis.get("confidence") or 0)
            tech_dir  = analysis.get("direction", "HOLD")

            bull_score = float(analysis.get("bull_score") or 0)
            bear_score = float(analysis.get("bear_score") or 0)

            # Filter 1: direction + minimum confidence + directional dominance
            loser  = min(bull_score, bear_score)
            winner = max(bull_score, bear_score)
            ratio  = (winner / loser) if loser > 0 else winner
            if tech_dir == "HOLD" or tech_conf < TECH_THRESHOLD or ratio < BULL_BEAR_RATIO:
                continue

            # Filter 2: RSI sanity — don't chase overbought BUYs or oversold SELLs
            indicators = analysis.get("indicators_snapshot", {})
            rsi = indicators.get("rsi")
            if rsi is not None:
                rsi = float(rsi)
                if tech_dir == "BUY" and rsi > RSI_OVERBOUGHT:
                    logger.debug(f"[scanner] {symbol}/{interval} BUY blocked — RSI={rsi:.1f} overbought")
                    continue
                if tech_dir == "SELL" and rsi < RSI_OVERSOLD:
                    logger.debug(f"[scanner] {symbol}/{interval} SELL blocked — RSI={rsi:.1f} oversold")
                    continue

            # Filter 3: Economic calendar block — suppress during macro events
            try:
                from .economic_calendar import is_blocked_by_calendar
                cal_blocked, cal_reason = is_blocked_by_calendar(symbol)
                if cal_blocked:
                    logger.info(f"[scanner] {symbol}/{interval} CALENDAR BLOCKED — {cal_reason}")
                    continue
            except Exception as cal_exc:
                logger.debug(f"[scanner] Calendar check skipped: {cal_exc}")

            # ── Step 2: LLM consensus (optional) ──────────────────────────────
            combined_conf = tech_conf
            combined_dir  = tech_dir
            llm_result    = {"consensus": {}, "individual": {}}

            if run_llm:
                try:
                    llm_result = run_consensus(symbol, interval, analysis)
                    consensus  = llm_result.get("consensus", {})
                    llm_conf   = float(consensus.get("confidence") or 0)
                    llm_dir    = consensus.get("verdict", "HOLD")
                    active_llm = int(consensus.get("active_models") or 0)

                    # Filter 3: LLM agreement gate — require majority agreement
                    agreement = float(consensus.get("agreement") or 0)
                    if agreement < LLM_AGREEMENT_MIN and active_llm >= 2:
                        logger.debug(f"[scanner] {symbol}/{interval} blocked — LLM agreement {agreement:.0f}% < {LLM_AGREEMENT_MIN}%")
                        combined_conf = 0  # will be filtered below
                    elif llm_dir == tech_dir:
                        # Aligned: LLM drives confidence (it's on 0-100 scale already)
                        combined_conf = round(llm_conf * 0.7 + tech_conf * 0.3, 1)
                        combined_dir  = tech_dir
                    elif llm_dir == "HOLD":
                        # LLM neutral — discount tech signal
                        combined_conf = round(tech_conf * 0.6, 1)
                        combined_dir  = tech_dir
                    else:
                        # Conflict — take stronger side with heavy penalty
                        combined_conf = round(max(llm_conf, tech_conf) * 0.45, 1)
                        combined_dir  = tech_dir if tech_conf >= llm_conf else llm_dir
                except Exception as exc:
                    logger.warning(f"[scanner] LLM fail {symbol}/{interval}: {exc}")
                    # Fall back to tech-only if LLM fails — need higher ratio to fire
                    combined_conf = round(tech_conf * 1.5, 1) if ratio >= 2.5 else tech_conf * 0.8
            else:
                # Tech-only mode: scale confidence by bull/bear dominance ratio
                combined_conf = round(min(tech_conf * ratio * 0.8, 85.0), 1)

            if combined_conf < COMBINED_THRESHOLD or combined_dir == "HOLD":
                continue

            # ── Step 3: Regime detection ───────────────────────────────────────
            regime_info = {"regime": "UNKNOWN"}
            try:
                from .regime_detector import detect_regime, apply_regime_adjustment
                raw_df = tech.get("_df")  # crypto_engine may not expose df; safe fallback
                if raw_df is not None and len(raw_df) >= 30:
                    regime_info = detect_regime(raw_df)
                    combined_conf, vol_blocked, regime_note = apply_regime_adjustment(
                        regime_info, combined_conf, combined_dir
                    )
                    if vol_blocked:
                        logger.info(f"[scanner] {symbol}/{interval} VOLATILE BLOCKED — {regime_note}")
                        continue
                    if combined_conf < COMBINED_THRESHOLD:
                        logger.debug(f"[scanner] {symbol}/{interval} post-regime conf {combined_conf:.1f}% too low")
                        continue
            except Exception as re_exc:
                logger.debug(f"[scanner] Regime detect skipped: {re_exc}")

            # ── Step 4: Build & broadcast signal ──────────────────────────────
            payload = _build_signal_payload(
                symbol, interval, tech, llm_result, combined_dir, combined_conf
            )

            # Filter 4: ML win probability gate
            win_prob = None
            try:
                win_prob = predict_win_prob(
                    direction=combined_dir,
                    entry_price=payload["entry_price"],
                    target=payload["take_profit_2"] or payload["take_profit_1"] or payload["entry_price"],
                    stop_loss=payload["stop_loss"],
                    confidence=combined_conf,
                )
                if win_prob is not None and win_prob < MIN_WIN_PROB:
                    logger.debug(f"[scanner] {symbol}/{interval} blocked — ML win_prob={win_prob:.2f} < {MIN_WIN_PROB}")
                    continue
            except Exception:
                pass  # ML model not trained yet — skip gate

            # Persist signal
            try:
                tf_label = f"[{interval}]"
                sig_id = create_broadcast_signal(
                    title=f"{symbol} {combined_dir} {tf_label}",
                    asset=symbol,
                    direction=combined_dir,
                    entry_price=payload["entry_price"],
                    target=payload["take_profit_2"] or payload["take_profit_1"] or payload["entry_price"],
                    stop_loss=payload["stop_loss"],
                    notes=payload["notes"][:500],
                    confidence=combined_conf,
                    ml_win_prob=win_prob,
                    take_profit_1=payload["take_profit_1"],
                    take_profit_2=payload["take_profit_2"],
                    take_profit_3=payload["take_profit_3"],
                )
                queue_signal_for_all_subscribers(sig_id)
                _mark_fired(symbol, interval)

                # Register in signal_outcomes_table as PENDING so ML can learn from it
                try:
                    from .storage import store_signal_outcome
                    store_signal_outcome({
                        "id":              str(sig_id),
                        "symbol":          symbol,
                        "direction":       combined_dir,
                        "entry_price":     payload["entry_price"],
                        "sl_price":        payload["stop_loss"],
                        "tp_prices":       [p for p in [
                            payload["take_profit_1"],
                            payload["take_profit_2"],
                            payload["take_profit_3"],
                        ] if p],
                        "confidence_score": combined_conf,
                        "timestamp_utc":   __import__("datetime").datetime.now(
                            __import__("datetime").timezone.utc
                        ).isoformat(),
                    })
                except Exception as oe:
                    logger.warning(f"[scanner] Outcome register failed for sig {sig_id}: {oe}")

                # Auto-start trade monitoring for this signal
                try:
                    from .trade_monitor import start_monitoring
                    start_monitoring(
                        signal_id=sig_id,
                        symbol=symbol,
                        direction=combined_dir,
                        entry_price=payload["entry_price"],
                        tp1=payload["take_profit_1"],
                        tp2=payload["take_profit_2"],
                        tp3=payload["take_profit_3"],
                        sl=payload["stop_loss"],
                    )
                    logger.info(f"[scanner] Trade monitor started for sig_id={sig_id}")
                except Exception as me:
                    logger.warning(f"[scanner] Monitor start failed: {me}")

                logger.info(
                    f"[scanner] ✅ SIGNAL FIRED: {symbol}/{interval} "
                    f"{combined_dir} conf={combined_conf:.1f}% sig_id={sig_id} "
                    f"win_prob={win_prob:.0%}" if win_prob else
                    f"[scanner] ✅ SIGNAL FIRED: {symbol}/{interval} "
                    f"{combined_dir} conf={combined_conf:.1f}% sig_id={sig_id}"
                )
                payload["signal_id"] = sig_id
                payload["win_prob"]  = win_prob
                fired_signals.append(payload)
            except Exception as exc:
                logger.error(f"[scanner] broadcast fail {symbol}/{interval}: {exc}")

    return fired_signals


def get_watchlist_status() -> list[dict]:
    """Return cooldown status for all pairs (for dashboard display)."""
    now = datetime.now(timezone.utc)
    status = []
    for sym in CRYPTO_WATCHLIST:
        for tf in TIMEFRAMES:
            key = f"{sym}_{tf}"
            last = _last_fired.get(key)
            remaining = 0
            if last:
                elapsed = (now - last).total_seconds() / 60
                remaining = max(0, COOLDOWN_MINUTES - elapsed)
            status.append({
                "symbol":        sym,
                "interval":      tf,
                "on_cooldown":   remaining > 0,
                "cooldown_mins": round(remaining, 1),
                "last_fired":    last.isoformat() if last else None,
            })
    return status
