"""
multi_scanner.py — Multi-asset signal scanner.

Extends the existing crypto-only scanner to cover Forex, Stocks, and
Commodities/Indices WITHOUT touching scanner.py at all.

Architecture
────────────
  scan_all_assets()
    ├── scan_once()           [existing crypto scanner — UNCHANGED]
    └── _scan_non_crypto()    [new: Forex / Stocks / Commodities / Indices]
          ├── universal_analyzer.analyze()
          ├── Sentiment boost via Firecrawl (read-only, never triggers signals)
          ├── LLM consensus (same as crypto scanner)
          └── Same quality gates: COMBINED_THRESHOLD, LLM_AGREEMENT_MIN,
                                  RSI_OVERBOUGHT/OVERSOLD, MIN_WIN_PROB
                                  COOLDOWN_MINUTES

Quality gates are imported from scanner.py so they stay in sync.
All fired signals flow through the SAME broadcast pipeline.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("baye.multi_scanner")

# Import quality gate constants from scanner (single source of truth)
from .scanner import (
    COMBINED_THRESHOLD,
    BULL_BEAR_RATIO,
    LLM_AGREEMENT_MIN,
    RSI_OVERBOUGHT,
    RSI_OVERSOLD,
    MIN_WIN_PROB,
    COOLDOWN_MINUTES,
    scan_once,          # existing crypto scan — called unchanged
)
from .asset_registry import active_assets, active_by_class

# Separate cooldown tracker for non-crypto assets
_last_fired_multi: dict[str, datetime] = {}

# Non-crypto asset classes to scan
_NON_CRYPTO_CLASSES = ("forex", "stock", "commodity", "index")

# Timeframes to scan for non-crypto (matches scanner.py TIMEFRAMES)
TIMEFRAMES = ["1h", "4h"]


# ── Cooldown helpers ──────────────────────────────────────────────────────────

def _is_on_cooldown(symbol: str, tf: str) -> bool:
    key = f"{symbol}_{tf}"
    last = _last_fired_multi.get(key)
    if last is None:
        return False
    return (datetime.now(timezone.utc) - last) < timedelta(minutes=COOLDOWN_MINUTES)


def _mark_fired(symbol: str, tf: str):
    _last_fired_multi[f"{symbol}_{tf}"] = datetime.now(timezone.utc)


# ── Sentiment boost (Firecrawl — read-only, never replaces signals) ───────────

def _sentiment_boost(symbol: str, direction: str) -> float:
    """
    Return a small confidence ADJUSTMENT [-5.0 .. +5.0] based on
    live news sentiment for the asset.
    Value is capped and used only ADDITIVELY — cannot create a signal alone.
    """
    try:
        from .sentiment import get_sentiment
        sent = get_sentiment(symbol)
        score = float(sent.get("score", 0.0))  # -1.0 .. +1.0
        label = sent.get("label", "NEUTRAL")

        if direction == "BUY" and label == "BULLISH":
            return round(min(score * 5.0, 5.0), 2)
        if direction == "SELL" and label == "BEARISH":
            return round(min(abs(score) * 5.0, 5.0), 2)
        if (direction == "BUY" and label == "BEARISH") or \
           (direction == "SELL" and label == "BULLISH"):
            return round(max(score * 5.0, -5.0), 2)  # slight penalty
    except Exception as exc:
        logger.debug(f"[multi] Sentiment fetch skipped for {symbol}: {exc}")
    return 0.0


# ── Non-crypto scan loop ──────────────────────────────────────────────────────

def _scan_non_crypto(run_llm: bool = True) -> list[dict]:
    """Scan Forex / Stocks / Commodities / Indices using universal_analyzer."""
    from .universal_analyzer import analyze as uni_analyze
    from .llm_consensus import run_consensus
    from .ml_trainer import predict_win_prob
    from .signal_dispatch import (
        create_broadcast_signal, queue_signal_for_all_subscribers,
    )
    from .storage import store_signal_outcome
    from .trade_monitor import start_monitoring

    fired_signals = []

    assets_to_scan = []
    for asset_class in _NON_CRYPTO_CLASSES:
        assets_to_scan.extend(active_by_class(asset_class))

    for asset_cfg in assets_to_scan:
        symbol = asset_cfg["symbol"]
        asset_class = asset_cfg["asset_class"]

        for interval in TIMEFRAMES:
            if _is_on_cooldown(symbol, interval):
                continue

            # ── Step 1: Universal analysis ────────────────────────────────────
            try:
                result = uni_analyze(symbol, interval=interval, limit=200, min_confidence=0)
            except Exception as exc:
                logger.warning(f"[multi] analysis failed {symbol}/{interval}: {exc}")
                continue

            analysis  = result.get("analysis", {})
            tech_conf = float(analysis.get("confidence") or 0)
            tech_dir  = analysis.get("direction", "HOLD")
            bull_score = float(analysis.get("bull_score") or 0)
            bear_score = float(analysis.get("bear_score") or 0)

            # Filter 1: direction + minimum confidence + directional dominance
            loser  = min(bull_score, bear_score)
            winner = max(bull_score, bear_score)
            ratio  = (winner / loser) if loser > 0 else winner
            if tech_dir == "HOLD" or tech_conf < 22.0 or ratio < BULL_BEAR_RATIO:
                continue

            # Filter 2: RSI sanity check
            indicators = analysis.get("indicators_snapshot", {})
            rsi = indicators.get("rsi")
            if rsi is not None:
                rsi = float(rsi)
                if tech_dir == "BUY" and rsi > RSI_OVERBOUGHT:
                    logger.debug(f"[multi] {symbol}/{interval} BUY blocked — RSI={rsi:.1f}")
                    continue
                if tech_dir == "SELL" and rsi < RSI_OVERSOLD:
                    logger.debug(f"[multi] {symbol}/{interval} SELL blocked — RSI={rsi:.1f}")
                    continue

            # Filter 3: Economic calendar block
            try:
                from .economic_calendar import is_blocked_by_calendar
                cal_blocked, cal_reason = is_blocked_by_calendar(symbol)
                if cal_blocked:
                    logger.info(f"[multi] {symbol}/{interval} CALENDAR BLOCKED — {cal_reason}")
                    continue
            except Exception as cal_exc:
                logger.debug(f"[multi] Calendar check skipped: {cal_exc}")

            # ── Step 2: Sentiment boost (Firecrawl — additive only) ───────────
            sentiment_adj = _sentiment_boost(symbol, tech_dir)

            # ── Step 3: LLM consensus ─────────────────────────────────────────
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
                    agreement  = float(consensus.get("agreement") or 0)

                    if agreement < LLM_AGREEMENT_MIN and active_llm >= 2:
                        logger.debug(f"[multi] {symbol} blocked — LLM agreement {agreement:.0f}%")
                        combined_conf = 0
                    elif llm_dir == tech_dir:
                        combined_conf = round(llm_conf * 0.7 + tech_conf * 0.3, 1)
                        combined_dir  = tech_dir
                    elif llm_dir == "HOLD":
                        combined_conf = round(tech_conf * 0.6, 1)
                    else:
                        combined_conf = round(max(llm_conf, tech_conf) * 0.45, 1)
                        combined_dir  = tech_dir if tech_conf >= llm_conf else llm_dir
                except Exception as exc:
                    logger.warning(f"[multi] LLM fail {symbol}/{interval}: {exc}")
                    combined_conf = round(tech_conf * 1.5, 1) if ratio >= 2.5 else tech_conf * 0.8
            else:
                combined_conf = round(min(tech_conf * ratio * 0.8, 85.0), 1)

            # Apply sentiment adjustment (capped ±5 pts — never the deciding factor)
            combined_conf = round(combined_conf + sentiment_adj, 1)

            if combined_conf < COMBINED_THRESHOLD or combined_dir == "HOLD":
                continue

            # ── Step 4: Regime detection ──────────────────────────────────────
            regime_info = {"regime": "UNKNOWN"}
            try:
                from .regime_detector import detect_regime, apply_regime_adjustment
                raw_df = result.get("_df")
                if raw_df is not None and len(raw_df) >= 30:
                    regime_info = detect_regime(raw_df)
                    combined_conf, vol_blocked, regime_note = apply_regime_adjustment(
                        regime_info, combined_conf, combined_dir
                    )
                    if vol_blocked:
                        logger.info(f"[multi] {symbol}/{interval} VOLATILE BLOCKED — {regime_note}")
                        continue
                    if combined_conf < COMBINED_THRESHOLD:
                        logger.debug(f"[multi] {symbol}/{interval} post-regime conf too low")
                        continue
            except Exception as re_exc:
                logger.debug(f"[multi] Regime detect skipped: {re_exc}")

            # ── Step 5: Build signal payload ──────────────────────────────────
            signal_raw = result.get("signal") or {}
            price = float(analysis.get("price") or signal_raw.get("entry_price") or 0)

            entry  = float(signal_raw.get("entry_price") or price)
            sl     = float(signal_raw.get("stop_loss") or price * (0.97 if combined_dir == "BUY" else 1.03))
            tp1    = signal_raw.get("take_profit_1")
            tp2    = signal_raw.get("take_profit_2")
            tp3    = signal_raw.get("take_profit_3")

            if not tp1:
                atr_est = abs(price - sl) / 1.5  # back-calc ATR from SL
                mult = 1 if combined_dir == "BUY" else -1
                tp1 = round(entry + mult * atr_est * 1.5 * 1.5, 6)
                tp2 = round(entry + mult * atr_est * 1.5 * 2.5, 6)
                tp3 = round(entry + mult * atr_est * 1.5 * 4.0, 6)

            consensus   = llm_result.get("consensus", {})
            active_llm  = consensus.get("active_models", 0)
            agreement   = consensus.get("agreement", 0)
            llm_summary = "; ".join(
                r.get("summary", "")[:100] for r in llm_result.get("individual", {}).values()
                if not r.get("error") and not r.get("skipped") and r.get("summary")
            )[:300]

            regime_tag  = consensus.get("regime", regime_info.get("regime", ""))
            catalyst    = consensus.get("catalyst", "")
            risk_level  = consensus.get("risk_level", "")
            notes = (
                f"Multi-scan {interval} [{asset_class.upper()}] | "
                f"{active_llm} LLMs agree ({agreement}%) | "
                f"RSI={indicators.get('rsi','?')} sentiment_adj={sentiment_adj:+.1f} "
                f"Regime={regime_tag} Risk={risk_level} | "
                f"Catalyst: {catalyst[:80] if catalyst else 'n/a'} | {llm_summary}"
            )

            payload = {
                "symbol":        symbol,
                "direction":     combined_dir,
                "entry_price":   round(entry, 6),
                "stop_loss":     round(float(sl), 6),
                "take_profit_1": round(float(tp1), 6) if tp1 else None,
                "take_profit_2": round(float(tp2), 6) if tp2 else None,
                "take_profit_3": round(float(tp3), 6) if tp3 else None,
                "confidence":    combined_conf,
                "interval":      interval,
                "asset_class":   asset_class,
                "notes":         notes,
            }

            # Filter 5: ML win probability gate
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
                    logger.debug(f"[multi] {symbol} blocked — ML win_prob={win_prob:.2f}")
                    continue
            except Exception:
                pass

            # ── Persist & broadcast ───────────────────────────────────────────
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

                # Register in signal_outcomes_table as PENDING
                try:
                    store_signal_outcome({
                        "id":              str(sig_id),
                        "symbol":          symbol,
                        "direction":       combined_dir,
                        "entry_price":     payload["entry_price"],
                        "sl_price":        payload["stop_loss"],
                        "tp_prices":       [p for p in [payload["take_profit_1"],
                                                         payload["take_profit_2"],
                                                         payload["take_profit_3"]] if p],
                        "confidence_score": combined_conf,
                        "timestamp_utc":   datetime.now(timezone.utc).isoformat(),
                    })
                except Exception as oe:
                    logger.warning(f"[multi] Outcome register failed: {oe}")

                # Start trade monitoring
                try:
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
                except Exception as me:
                    logger.warning(f"[multi] Monitor start failed: {me}")

                logger.info(
                    f"[multi] ✅ SIGNAL: {symbol}/{interval} [{asset_class}] "
                    f"{combined_dir} conf={combined_conf:.1f}% sig_id={sig_id}"
                )
                payload["signal_id"] = sig_id
                payload["win_prob"]  = win_prob
                fired_signals.append(payload)
            except Exception as exc:
                logger.error(f"[multi] broadcast fail {symbol}/{interval}: {exc}")

    return fired_signals


# ── Public API ────────────────────────────────────────────────────────────────

def scan_all_assets(run_llm: bool = True) -> list[dict]:
    """
    Full multi-asset scan cycle.
    1. Crypto via existing scan_once() — UNCHANGED
    2. Forex / Stocks / Commodities / Indices via _scan_non_crypto()
    Returns combined list of all fired signals.
    """
    all_fired = []

    # Crypto — existing scanner, untouched
    try:
        crypto_fired = scan_once(run_llm=run_llm)
        if crypto_fired:
            for s in crypto_fired:
                s.setdefault("asset_class", "crypto")
            all_fired.extend(crypto_fired)
            logger.info(f"[multi] Crypto scan: {len(crypto_fired)} signal(s)")
    except Exception as exc:
        logger.error(f"[multi] Crypto scan error: {exc}")

    # Multi-asset non-crypto
    try:
        multi_fired = _scan_non_crypto(run_llm=run_llm)
        if multi_fired:
            all_fired.extend(multi_fired)
            logger.info(f"[multi] Multi-asset scan: {len(multi_fired)} signal(s)")
    except Exception as exc:
        logger.error(f"[multi] Multi-asset scan error: {exc}")

    return all_fired


def get_multi_watchlist_status() -> dict:
    """Return scan coverage summary for dashboard display."""
    result: dict[str, list[dict]] = {}
    for asset_class in ("crypto", "forex", "stock", "commodity", "index"):
        assets = active_by_class(asset_class)
        statuses = []
        for a in assets:
            sym = a["symbol"]
            statuses.append({
                "symbol":     sym,
                "display":    a.get("display", sym),
                "asset_class": asset_class,
                "provider":   a.get("provider", "binance"),
                "on_cooldown_1h": _is_on_cooldown(sym, "1h"),
                "on_cooldown_4h": _is_on_cooldown(sym, "4h"),
            })
        result[asset_class] = statuses
    return result
