"""
signal_dispatch.py — Broadcast signal store, subscriber registry, delivery queue.

Tables (SQLite via SQLAlchemy, same ENGINE/METADATA as storage.py):
  broadcast_signals  — manually entered signals
  subscribers        — FREE / PAID contacts (WhatsApp or Telegram)
  delivery_queue     — per-subscriber delivery jobs with timestamps
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import Column, Float, Integer, String, Table, Text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.sql import select

from .storage import ENGINE, METADATA

# ── Tables ─────────────────────────────────────────────────────────────────────

broadcast_signals_table = Table(
    "broadcast_signals",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("title", String, nullable=False),
    Column("asset", String, nullable=False),
    Column("direction", String, nullable=False),   # BUY | SELL
    Column("entry_price", Float, nullable=False),
    Column("target", Float, nullable=False),
    Column("stop_loss", Float, nullable=False),
    Column("notes", Text, nullable=True),
    Column("created_at", String, nullable=False),
    Column("ml_win_prob", Float, nullable=True),
    Column("confidence", Float, nullable=True, default=0.0),
    Column("take_profit_1", Float, nullable=True),
    Column("take_profit_2", Float, nullable=True),
    Column("take_profit_3", Float, nullable=True),
    Column("dispatched", Integer, nullable=False, default=0),
)

subscribers_table = Table(
    "subscribers",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("name", String, nullable=True),
    Column("contact", String, nullable=False, unique=True),  # primary delivery address (phone or telegram chat_id)
    Column("channel", String, nullable=False),               # whatsapp | telegram
    Column("phone", String, nullable=True),                  # E.164 phone number (always stored)
    Column("telegram_id", String, nullable=True),            # Telegram chat_id if applicable
    Column("tier", String, nullable=False, default="FREE"),  # FREE | BASIC | PRO | VIP
    Column("payment_status", String, nullable=False, default="FREE"),  # FREE|PENDING|ACTIVE|EXPIRED|CANCELLED
    Column("monthly_rate", Float, nullable=False, default=0.0),
    Column("expires_at", String, nullable=True),             # ISO date UTC, null = never expires
    Column("joined_at", String, nullable=False, default=""),
    Column("notes", String, nullable=True),
    Column("active", Integer, nullable=False, default=1),
)

delivery_queue_table = Table(
    "delivery_queue",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("signal_id", Integer, nullable=False),
    Column("subscriber_id", Integer, nullable=False),
    Column("deliver_at", String, nullable=False),   # ISO UTC
    Column("delivered_at", String, nullable=True),
    Column("status", String, nullable=False, default="PENDING"),  # PENDING|SENT|FAILED
    Column("error", Text, nullable=True),
)

METADATA.create_all(ENGINE)

# ── Schema migration (adds new columns to existing SQLite databases) ───────────
_BROADCAST_COLS = [
    ("confidence",    "FLOAT DEFAULT 0"),
    ("take_profit_1", "FLOAT"),
    ("take_profit_2", "FLOAT"),
    ("take_profit_3", "FLOAT"),
    ("asset_class",   "TEXT DEFAULT 'crypto'"),
]
_SUBSCRIBER_COLS = [
    ("phone",          "TEXT"),
    ("telegram_id",    "TEXT"),
    ("payment_status", "TEXT DEFAULT 'FREE'"),
    ("monthly_rate",   "FLOAT DEFAULT 0"),
    ("expires_at",     "TEXT"),
    ("joined_at",      "TEXT DEFAULT ''"),
    ("notes",          "TEXT"),
]
with ENGINE.begin() as _conn:
    for _col, _typ in _BROADCAST_COLS:
        try:
            _conn.execute(__import__("sqlalchemy").text(
                f"ALTER TABLE broadcast_signals ADD COLUMN {_col} {_typ}"
            ))
        except Exception:
            pass
    for _col, _typ in _SUBSCRIBER_COLS:
        try:
            _conn.execute(__import__("sqlalchemy").text(
                f"ALTER TABLE subscribers ADD COLUMN {_col} {_typ}"
            ))
        except Exception:
            pass


# ── Broadcast Signals ──────────────────────────────────────────────────────────

def create_broadcast_signal(
    title: str,
    asset: str,
    direction: str,
    entry_price: float,
    target: float,
    stop_loss: float,
    notes: str | None = None,
    ml_win_prob: float | None = None,
    confidence: float = 0.0,
    take_profit_1: float | None = None,
    take_profit_2: float | None = None,
    take_profit_3: float | None = None,
    asset_class: str = "crypto",
) -> int:
    from .asset_registry import resolve_asset_class
    _asset_class = asset_class or resolve_asset_class(asset)
    now = datetime.now(timezone.utc).isoformat()
    with ENGINE.begin() as conn:
        result = conn.execute(
            broadcast_signals_table.insert().values(
                title=title,
                asset=asset.upper(),
                direction=direction.upper(),
                entry_price=entry_price,
                target=target,
                stop_loss=stop_loss,
                notes=notes,
                created_at=now,
                ml_win_prob=ml_win_prob,
                confidence=confidence,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_2,
                take_profit_3=take_profit_3,
                dispatched=0,
            )
        )
        sig_id = result.inserted_primary_key[0]

    # Write asset_class (via ALTER-TABLE-safe update)
    try:
        with ENGINE.begin() as conn:
            conn.execute(__import__("sqlalchemy").text(
                f"UPDATE broadcast_signals SET asset_class=:ac WHERE id=:id"
            ), {"ac": _asset_class, "id": sig_id})
    except Exception:
        pass  # Column may not exist yet — migration runs on next startup
    return sig_id


def get_broadcast_signal(signal_id: int) -> dict | None:
    with ENGINE.connect() as conn:
        row = conn.execute(
            select(broadcast_signals_table).where(
                broadcast_signals_table.c.id == signal_id
            )
        ).first()
    return _row_to_signal(row) if row else None


def list_broadcast_signals(limit: int = 50) -> list[dict]:
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(broadcast_signals_table)
            .order_by(broadcast_signals_table.c.id.desc())
            .limit(limit)
        ).fetchall()
    return [_row_to_signal(r) for r in rows]


def mark_signal_dispatched(signal_id: int):
    with ENGINE.begin() as conn:
        conn.execute(
            broadcast_signals_table.update()
            .where(broadcast_signals_table.c.id == signal_id)
            .values(dispatched=1)
        )


def _row_to_signal(row) -> dict:
    from .asset_registry import resolve_asset_class
    asset = getattr(row, "asset", "")
    return {
        "id":           row.id,
        "title":        row.title,
        "asset":        asset,
        "direction":    row.direction,
        "entry_price":  row.entry_price,
        "target":       row.target,
        "stop_loss":    row.stop_loss,
        "notes":        row.notes,
        "created_at":   row.created_at,
        "ml_win_prob":  row.ml_win_prob,
        "confidence":   getattr(row, "confidence", 0) or 0,
        "take_profit_1": getattr(row, "take_profit_1", None),
        "take_profit_2": getattr(row, "take_profit_2", None),
        "take_profit_3": getattr(row, "take_profit_3", None),
        "dispatched":   bool(row.dispatched),
        "asset_class":  getattr(row, "asset_class", None) or resolve_asset_class(asset),
    }


def record_signal_outcome(signal_id: int, outcome: str):
    """Record WIN/LOSS for a broadcast signal into signal_outcomes_table for ML training."""
    sig = get_broadcast_signal(signal_id)
    if sig is None:
        return
    from .storage import ENGINE as _ENG, signal_outcomes_table as _OT
    from sqlalchemy.dialects.sqlite import insert as _ins
    now = datetime.now(timezone.utc).isoformat()
    with _ENG.begin() as conn:
        stmt = _ins(_OT).values(
            signal_id=str(signal_id),
            symbol=sig["asset"],
            direction=sig["direction"],
            entry_price=sig["entry_price"],
            sl_price=sig["stop_loss"],
            tp_price=sig.get("take_profit_2") or sig.get("take_profit_1") or sig["target"],
            confidence=sig.get("confidence", 50.0),
            opened_at=sig["created_at"],
            outcome=outcome,
        ).on_conflict_do_update(
            index_elements=["signal_id"],
            set_=dict(outcome=outcome),
        )
        conn.execute(stmt)


# ── Tier pricing ───────────────────────────────────────────────────────────────

TIER_RATES: dict[str, float] = {
    "FREE":   0.0,
    "BASIC":  15_000.0,   # ₦15,000/month
    "PRO":    35_000.0,   # ₦35,000/month
    "VIP":    75_000.0,   # ₦75,000/month
}

# Legacy "PAID" maps to PRO
def _norm_tier(tier: str) -> str:
    t = tier.upper()
    return "PRO" if t == "PAID" else t if t in TIER_RATES else "FREE"

def _tier_payment_status(tier: str) -> str:
    return "FREE" if tier == "FREE" else "ACTIVE"


# ── Subscribers ────────────────────────────────────────────────────────────────

def add_subscriber(
    contact: str,
    channel: str,
    tier: str = "FREE",
    name: str | None = None,
    phone: str | None = None,
    telegram_id: str | None = None,
    expires_at: str | None = None,
    payment_status: str | None = None,
    notes: str | None = None,
) -> int:
    tier_norm = _norm_tier(tier)
    rate = TIER_RATES.get(tier_norm, 0.0)
    ps   = payment_status or _tier_payment_status(tier_norm)
    now  = datetime.now(timezone.utc).isoformat()

    # Infer phone / telegram_id from contact + channel
    if channel.lower() == "telegram" and not telegram_id:
        telegram_id = contact
    if channel.lower() == "whatsapp" and not phone:
        phone = contact

    with ENGINE.begin() as conn:
        stmt = sqlite_insert(subscribers_table).values(
            name=name,
            contact=contact,
            channel=channel.lower(),
            phone=phone,
            telegram_id=telegram_id,
            tier=tier_norm,
            payment_status=ps,
            monthly_rate=rate,
            expires_at=expires_at,
            joined_at=now,
            notes=notes,
            active=1,
        ).on_conflict_do_update(
            index_elements=["contact"],
            set_=dict(
                channel=channel.lower(),
                tier=tier_norm,
                payment_status=ps,
                monthly_rate=rate,
                active=1,
                name=name,
                phone=phone,
                telegram_id=telegram_id,
                expires_at=expires_at,
                notes=notes,
            ),
        )
        result = conn.execute(stmt)
        return result.inserted_primary_key[0]


def update_subscriber(subscriber_id: int, updates: dict) -> bool:
    """Update arbitrary fields. Returns True if row found."""
    if "tier" in updates:
        updates["tier"] = _norm_tier(updates["tier"])
        if "monthly_rate" not in updates:
            updates["monthly_rate"] = TIER_RATES.get(updates["tier"], 0.0)
        if "payment_status" not in updates:
            updates["payment_status"] = _tier_payment_status(updates["tier"])
    with ENGINE.begin() as conn:
        result = conn.execute(
            subscribers_table.update()
            .where(subscribers_table.c.id == subscriber_id)
            .values(**updates)
        )
        return result.rowcount > 0


def remove_subscriber(subscriber_id: int):
    with ENGINE.begin() as conn:
        conn.execute(
            subscribers_table.update()
            .where(subscribers_table.c.id == subscriber_id)
            .values(active=0)
        )


def delete_subscriber(subscriber_id: int):
    """Hard delete."""
    with ENGINE.begin() as conn:
        conn.execute(
            subscribers_table.delete()
            .where(subscribers_table.c.id == subscriber_id)
        )


def expire_subscribers() -> list[int]:
    """
    Downgrade any subscriber whose expires_at is in the past to FREE tier.
    Returns list of subscriber IDs that were downgraded.
    """
    now = datetime.now(timezone.utc).isoformat()
    expired_ids = []
    with ENGINE.begin() as conn:
        rows = conn.execute(
            select(subscribers_table).where(
                subscribers_table.c.active == 1,
                subscribers_table.c.expires_at != None,
                subscribers_table.c.expires_at < now,
                subscribers_table.c.tier != "FREE",
            )
        ).fetchall()
        for r in rows:
            conn.execute(
                subscribers_table.update()
                .where(subscribers_table.c.id == r.id)
                .values(tier="FREE", payment_status="EXPIRED", monthly_rate=0.0)
            )
            expired_ids.append(r.id)
    return expired_ids


def _row_to_subscriber(r) -> dict:
    return {
        "id":             r.id,
        "name":           r.name,
        "contact":        r.contact,
        "channel":        r.channel,
        "phone":          getattr(r, "phone", None),
        "telegram_id":    getattr(r, "telegram_id", None),
        "tier":           getattr(r, "tier", "FREE"),
        "payment_status": getattr(r, "payment_status", "FREE"),
        "monthly_rate":   float(getattr(r, "monthly_rate", 0) or 0),
        "expires_at":     getattr(r, "expires_at", None),
        "joined_at":      getattr(r, "joined_at", None),
        "notes":          getattr(r, "notes", None),
        "active":         bool(r.active),
    }


def list_subscribers(tier: str | None = None, channel: str | None = None, include_inactive: bool = False) -> list[dict]:
    with ENGINE.connect() as conn:
        query = select(subscribers_table)
        if not include_inactive:
            query = query.where(subscribers_table.c.active == 1)
        if tier:
            query = query.where(subscribers_table.c.tier == _norm_tier(tier))
        if channel:
            query = query.where(subscribers_table.c.channel == channel.lower())
        query = query.order_by(subscribers_table.c.id.desc())
        rows = conn.execute(query).fetchall()
    return [_row_to_subscriber(r) for r in rows]


def get_subscriber_stats() -> dict:
    """Revenue + subscriber counts for the dashboard."""
    from calendar import monthrange
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()

    subs = list_subscribers(include_inactive=False)
    total      = len(subs)
    free_count = sum(1 for s in subs if s["tier"] == "FREE")
    paid_count = total - free_count

    # Revenue = sum of monthly_rate for all active non-free subscribers
    revenue_month = sum(s["monthly_rate"] for s in subs if s["tier"] != "FREE")

    # Signals sent today
    today = now.date().isoformat()
    with ENGINE.connect() as conn:
        sent_today = conn.execute(
            __import__("sqlalchemy").text(
                "SELECT COUNT(*) FROM delivery_queue WHERE status='SENT' AND delivered_at >= :today"
            ),
            {"today": today}
        ).scalar() or 0

    # Expiring within 7 days
    week_ahead = (now + timedelta(days=7)).isoformat()
    expiring_soon = sum(
        1 for s in subs
        if s.get("expires_at") and s["tier"] != "FREE" and s["expires_at"] <= week_ahead
    )

    tier_breakdown = {"FREE": 0, "BASIC": 0, "PRO": 0, "VIP": 0}
    for s in subs:
        t = _norm_tier(s["tier"])  # normalise legacy "PAID" → "PRO"
        if t in tier_breakdown:
            tier_breakdown[t] += 1

    return {
        "total":          total,
        "free":           free_count,
        "paid":           paid_count,
        "tier_breakdown": tier_breakdown,
        "revenue_month":  round(revenue_month, 2),
        "signals_today":  sent_today,
        "expiring_soon":  expiring_soon,
    }


# ── Delivery Queue ─────────────────────────────────────────────────────────────

def enqueue_delivery(signal_id: int, subscriber_id: int, deliver_at: datetime):
    with ENGINE.begin() as conn:
        conn.execute(
            delivery_queue_table.insert().values(
                signal_id=signal_id,
                subscriber_id=subscriber_id,
                deliver_at=deliver_at.isoformat(),
                status="PENDING",
            )
        )


def get_pending_deliveries(now: datetime) -> list[dict]:
    """Return all PENDING deliveries that are due by `now`."""
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(delivery_queue_table).where(
                delivery_queue_table.c.status == "PENDING",
                delivery_queue_table.c.deliver_at <= now.isoformat(),
            )
        ).fetchall()
    return [
        {
            "id": r.id,
            "signal_id": r.signal_id,
            "subscriber_id": r.subscriber_id,
            "deliver_at": r.deliver_at,
        }
        for r in rows
    ]


def mark_delivery_sent(delivery_id: int):
    now = datetime.now(timezone.utc).isoformat()
    with ENGINE.begin() as conn:
        conn.execute(
            delivery_queue_table.update()
            .where(delivery_queue_table.c.id == delivery_id)
            .values(status="SENT", delivered_at=now)
        )


def mark_delivery_failed(delivery_id: int, error: str):
    with ENGINE.begin() as conn:
        conn.execute(
            delivery_queue_table.update()
            .where(delivery_queue_table.c.id == delivery_id)
            .values(status="FAILED", error=error[:500])
        )


def queue_signal_for_all_subscribers(signal_id: int) -> int:
    """
    Enqueue signal delivery for every active subscriber.
    PAID  → immediate delivery
    FREE  → delayed by 2 hours
    Returns number of subscribers queued.
    """
    now  = datetime.now(timezone.utc)
    subs = list_subscribers()
    for sub in subs:
        delay = timedelta(hours=2) if sub["tier"] == "FREE" else timedelta(0)
        enqueue_delivery(signal_id, sub["id"], now + delay)
    return len(subs)


def get_delivery_stats(signal_id: int) -> dict:
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(delivery_queue_table).where(
                delivery_queue_table.c.signal_id == signal_id
            )
        ).fetchall()
    total  = len(rows)
    sent   = sum(1 for r in rows if r.status == "SENT")
    failed = sum(1 for r in rows if r.status == "FAILED")
    pending = sum(1 for r in rows if r.status == "PENDING")
    return {"total": total, "sent": sent, "failed": failed, "pending": pending}
