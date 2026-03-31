"""
trade_monitor.py — Real-time trade outcome monitoring.

After a signal is broadcast, this module tracks the live price until:
  - TP1 hit → "🎯 TARGET 1 SMASHED! Take partial profits."
  - TP2 hit → "🎯 TARGET 2 SMASHED! Move SL to entry (risk-free)."
  - TP3 hit → "🏆 TARGET 3 SMASHED! Full target reached. Close trade."
  - SL hit  → "🛑 STOP LOSS HIT — Exit now to protect capital."

Runs every 2 minutes via APScheduler. Polls Binance REST for current price.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import Column, Float, Integer, String, Table, Text
from sqlalchemy.sql import select

from .storage import ENGINE, METADATA

log = logging.getLogger("baye.monitor")

# ── Table ──────────────────────────────────────────────────────────────────────

monitored_trades_table = Table(
    "monitored_trades",
    METADATA,
    Column("id",          Integer, primary_key=True),
    Column("signal_id",   Integer, nullable=False),
    Column("symbol",      String,  nullable=False),
    Column("direction",   String,  nullable=False),   # BUY | SELL
    Column("entry_price", Float,   nullable=False),
    Column("tp1",         Float,   nullable=True),
    Column("tp2",         Float,   nullable=True),
    Column("tp3",         Float,   nullable=True),
    Column("sl",          Float,   nullable=False),
    Column("status",      String,  nullable=False, default="ACTIVE"),
    # ACTIVE | TP1_HIT | TP2_HIT | TP3_HIT | SL_HIT | CLOSED
    Column("tp1_hit",     Integer, nullable=False, default=0),
    Column("tp2_hit",     Integer, nullable=False, default=0),
    Column("tp3_hit",     Integer, nullable=False, default=0),
    Column("created_at",  String,  nullable=False),
    Column("closed_at",   String,  nullable=True),
    Column("notes",       Text,    nullable=True),
)

METADATA.create_all(ENGINE)

_BINANCE_BASE = "https://api.binance.com"
_TIMEOUT = 10


# ── Price fetch ────────────────────────────────────────────────────────────────

def _get_price(symbol: str) -> float | None:
    try:
        resp = httpx.get(
            f"{_BINANCE_BASE}/api/v3/ticker/price",
            params={"symbol": symbol.upper()},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        return float(resp.json()["price"])
    except Exception as exc:
        log.warning(f"[monitor] Price fetch failed for {symbol}: {exc}")
        return None


# ── Notification builder ───────────────────────────────────────────────────────

def _fmt_price(p) -> str:
    if p is None:
        return "—"
    p = float(p)
    return f"{p:,.2f}" if p >= 1000 else f"{p:.5f}" if p < 1 else f"{p:.4f}"


def _target_msg(trade: dict, level: int, price: float) -> str:
    sym = trade["symbol"].replace("USDT", "/USDT")
    tp_labels = {1: "TARGET 1", 2: "TARGET 2 — Move SL to entry (risk-free!)", 3: "FINAL TARGET"}
    emojis    = {1: "🎯", 2: "🎯🎯", 3: "🏆"}
    actions   = {
        1: "Take 30-40% profits. Remaining position still live.",
        2: "Move Stop Loss to entry price — you are now RISK FREE.\nTake 30-40% more profits.",
        3: "CLOSE YOUR FULL POSITION. Maximum profit achieved! 💰",
    }
    return (
        f"{'━' * 30}\n"
        f"{emojis[level]} *TARGET {level} SMASHED!*\n"
        f"{'━' * 30}\n\n"
        f"📌 *{sym} {trade['direction']}*\n"
        f"🎯 *{tp_labels[level]}* hit at *{_fmt_price(price)}*\n\n"
        f"✅ *Action Required:*\n{actions[level]}\n\n"
        f"📊 Entry was: {_fmt_price(trade['entry_price'])}\n"
        f"{'━' * 30}\n"
        f"_Eagles Den — AI-powered crypto & FX signals_"
    )


def _sl_msg(trade: dict, price: float) -> str:
    sym = trade["symbol"].replace("USDT", "/USDT")
    return (
        f"{'━' * 30}\n"
        f"🛑 *STOP LOSS HIT — EXIT NOW*\n"
        f"{'━' * 30}\n\n"
        f"📌 *{sym} {trade['direction']}*\n"
        f"Price reached SL at *{_fmt_price(price)}*\n\n"
        f"❗ *Close your position immediately.*\n"
        f"Risk management protected your capital.\n\n"
        f"📊 Entry was: {_fmt_price(trade['entry_price'])}\n"
        f"{'━' * 30}\n"
        f"_Eagles Den — AI-powered crypto & FX signals_"
    )


# ── CRUD ───────────────────────────────────────────────────────────────────────

def start_monitoring(
    signal_id: int,
    symbol: str,
    direction: str,
    entry_price: float,
    tp1: float | None,
    tp2: float | None,
    tp3: float | None,
    sl: float,
) -> int:
    """Register a signal for live trade monitoring. Returns monitor ID."""
    now = datetime.now(timezone.utc).isoformat()
    with ENGINE.begin() as conn:
        result = conn.execute(
            monitored_trades_table.insert().values(
                signal_id=signal_id,
                symbol=symbol.upper(),
                direction=direction.upper(),
                entry_price=entry_price,
                tp1=tp1, tp2=tp2, tp3=tp3,
                sl=sl,
                status="ACTIVE",
                tp1_hit=0, tp2_hit=0, tp3_hit=0,
                created_at=now,
            )
        )
        return result.inserted_primary_key[0]


def list_active_trades() -> list[dict]:
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(monitored_trades_table)
            .where(monitored_trades_table.c.status.in_(["ACTIVE", "TP1_HIT", "TP2_HIT"]))
            .order_by(monitored_trades_table.c.id.desc())
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def list_all_trades(limit: int = 50) -> list[dict]:
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(monitored_trades_table)
            .order_by(monitored_trades_table.c.id.desc())
            .limit(limit)
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def _update_trade(trade_id: int, **kwargs):
    with ENGINE.begin() as conn:
        conn.execute(
            monitored_trades_table.update()
            .where(monitored_trades_table.c.id == trade_id)
            .values(**kwargs)
        )


def _record_outcome(signal_id: int, outcome: str):
    """
    Record WIN or LOSS for a signal in signal_outcomes_table and trigger model retrain.
    signal_id is the integer PK from broadcast_signals; stored as string in outcomes table.
    """
    try:
        from .storage import update_signal_outcome
        update_signal_outcome(str(signal_id), outcome)
        log.info(f"[monitor] Outcome recorded: signal_id={signal_id} → {outcome}")
    except Exception as exc:
        log.warning(f"[monitor] Could not record outcome for signal {signal_id}: {exc}")
        return

    # Retrain model in background so the next signal benefits immediately
    try:
        from .ml_trainer import train_model
        result = train_model()
        if result.get("trained"):
            log.info(
                f"[monitor] ML retrain ✅ — {result['algorithm']} "
                f"samples={result['samples']} wins={result['wins']} losses={result['losses']} "
                f"acc={result.get('cv_accuracy')}"
            )
        else:
            log.debug(f"[monitor] ML retrain skipped: {result.get('reason')}")
    except Exception as exc:
        log.warning(f"[monitor] ML retrain failed: {exc}")


# ── Core monitor loop ──────────────────────────────────────────────────────────

def check_trades() -> list[dict]:
    """
    Called every 2 minutes by APScheduler.
    Checks each active trade against current Binance price.
    Returns list of triggered events.
    """
    from .signal_dispatch import list_subscribers
    from .notifiers import dispatch

    active = list_active_trades()
    if not active:
        return []

    events = []
    subs = list_subscribers()

    for trade in active:
        tid     = trade["id"]
        symbol  = trade["symbol"]
        direction = trade["direction"]
        price   = _get_price(symbol)

        if price is None:
            continue

        tp1 = trade.get("tp1")
        tp2 = trade.get("tp2")
        tp3 = trade.get("tp3")
        sl  = trade["sl"]

        is_buy = direction == "BUY"

        def _tp_hit(tp_val):
            if not tp_val:
                return False
            return price >= tp_val if is_buy else price <= tp_val

        def _sl_hit():
            return price <= sl if is_buy else price >= sl

        # ── SL hit ────────────────────────────────────────────────────────────
        if _sl_hit():
            log.info(f"[monitor] SL HIT: {symbol} @ {price} (SL={sl})")
            msg = _sl_msg(trade, price)
            _broadcast_alert(subs, dispatch, symbol, msg)
            _update_trade(tid, status="SL_HIT", closed_at=datetime.now(timezone.utc).isoformat())
            events.append({"trade_id": tid, "symbol": symbol, "event": "SL_HIT", "price": price})
            # Record LOSS outcome → feeds ML training
            _record_outcome(trade["signal_id"], "LOSS")
            continue

        # ── TP3 hit ───────────────────────────────────────────────────────────
        if tp3 and _tp_hit(tp3) and not trade.get("tp2_hit"):
            # Fast move straight to TP3 — still a WIN
            log.info(f"[monitor] TP3 HIT (fast): {symbol} @ {price}")
            msg = _target_msg(trade, 3, price)
            _broadcast_alert(subs, dispatch, symbol, msg)
            _update_trade(tid, status="TP3_HIT", tp1_hit=1, tp2_hit=1, closed_at=datetime.now(timezone.utc).isoformat())
            events.append({"trade_id": tid, "symbol": symbol, "event": "TP3_HIT", "price": price})
            _record_outcome(trade["signal_id"], "WIN")
            continue

        if tp3 and _tp_hit(tp3) and trade.get("tp2_hit"):
            log.info(f"[monitor] TP3 HIT: {symbol} @ {price}")
            msg = _target_msg(trade, 3, price)
            _broadcast_alert(subs, dispatch, symbol, msg)
            _update_trade(tid, status="TP3_HIT", closed_at=datetime.now(timezone.utc).isoformat())
            events.append({"trade_id": tid, "symbol": symbol, "event": "TP3_HIT", "price": price})
            _record_outcome(trade["signal_id"], "WIN")
            continue

        # ── TP2 hit ───────────────────────────────────────────────────────────
        if tp2 and _tp_hit(tp2) and not trade.get("tp2_hit"):
            log.info(f"[monitor] TP2 HIT: {symbol} @ {price}")
            msg = _target_msg(trade, 2, price)
            _broadcast_alert(subs, dispatch, symbol, msg)
            _update_trade(tid, status="TP2_HIT", tp2_hit=1)
            events.append({"trade_id": tid, "symbol": symbol, "event": "TP2_HIT", "price": price})
            # TP2 hit = good partial win; record WIN if no TP3 set
            if not tp3:
                _record_outcome(trade["signal_id"], "WIN")
            continue

        # ── TP1 hit ───────────────────────────────────────────────────────────
        if tp1 and _tp_hit(tp1) and not trade.get("tp1_hit"):
            log.info(f"[monitor] TP1 HIT: {symbol} @ {price}")
            msg = _target_msg(trade, 1, price)
            _broadcast_alert(subs, dispatch, symbol, msg)
            _update_trade(tid, status="TP1_HIT", tp1_hit=1)
            events.append({"trade_id": tid, "symbol": symbol, "event": "TP1_HIT", "price": price})
            # TP1 alone not enough — wait for TP2/TP3 or SL to decide outcome

    return events


def _broadcast_alert(subs, dispatch_fn, symbol: str, message: str):
    """Send a raw text alert to all active subscribers."""
    import httpx as _httpx
    import os

    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    for sub in subs:
        try:
            if sub["channel"] == "telegram" and token:
                _httpx.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": sub["contact"], "text": message, "parse_mode": "Markdown"},
                    timeout=10,
                )
            elif sub["channel"] in ("whatsapp", "callmebot"):
                # Use plain text for WhatsApp
                plain = message.replace("*", "").replace("_", "")
                callmebot_key = os.getenv("CALLMEBOT_API_KEY", "")
                if callmebot_key:
                    phone = sub["contact"].lstrip("+").replace(" ", "")
                    _httpx.get(
                        "https://api.callmebot.com/whatsapp.php",
                        params={"phone": phone, "text": plain, "apikey": callmebot_key},
                        timeout=10,
                    )
            elif sub["channel"] == "email":
                _send_email_alert(sub["contact"], message.replace("*", "").replace("_", ""))
        except Exception as exc:
            log.warning(f"[monitor] Alert send failed for sub {sub['id']}: {exc}")


def _send_email_alert(to_email: str, text: str):
    import os, smtplib
    from email.mime.text import MIMEText
    host = os.getenv("SMTP_HOST", "")
    if not host:
        return
    msg = MIMEText(text)
    msg["Subject"] = "🎯 Eagles Den Trade Alert"
    msg["From"]    = os.getenv("SMTP_FROM", os.getenv("SMTP_USER", ""))
    msg["To"]      = to_email
    try:
        with smtplib.SMTP_SSL(host, int(os.getenv("SMTP_PORT", "465"))) as s:
            s.login(os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", ""))
            s.sendmail(msg["From"], [to_email], msg.as_string())
    except Exception as exc:
        log.warning(f"[monitor] Email alert failed to {to_email}: {exc}")
