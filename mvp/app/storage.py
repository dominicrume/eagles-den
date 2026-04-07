import json
import os
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import Table, Column, Integer, String, Float, LargeBinary, Text, MetaData, create_engine
from sqlalchemy.sql import select

from .secrets import encrypt_secret, decrypt_secret

ROOT = Path(__file__).resolve().parents[1]

# ── Database engine ────────────────────────────────────────────────────────────
# Production: DATABASE_URL set via Secret Manager → Cloud SQL PostgreSQL
# Local dev:  falls back to SQLite
_DATABASE_URL = os.getenv("DATABASE_URL")
if _DATABASE_URL:
    # psycopg2 requires postgresql:// scheme
    if _DATABASE_URL.startswith("postgres://"):
        _DATABASE_URL = _DATABASE_URL.replace("postgres://", "postgresql://", 1)
    ENGINE = create_engine(_DATABASE_URL, future=True, pool_pre_ping=True)
    from sqlalchemy.dialects.postgresql import insert as _upsert_insert
else:
    DB_PATH = ROOT / "data" / "bfx.sqlite"
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    ENGINE = create_engine(f"sqlite:///{DB_PATH}", future=True)
    from sqlalchemy.dialects.sqlite import insert as _upsert_insert  # type: ignore[no-redef]

METADATA = MetaData()

# Export the right insert dialect for upserts (used by this module and signal_dispatch)
sqlite_insert = _upsert_insert  # legacy alias kept so signal_dispatch import works

users_table = Table(
    "users",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("user_id", String, nullable=False, unique=True),
    Column("password_hash", String, nullable=False),
    Column("subscribed", Integer, nullable=False, default=0),
    Column("execution_enabled", Integer, nullable=False, default=0),
    Column("is_admin", Integer, nullable=False, default=0),
)

broker_table = Table(
    "brokers",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("user_id", String, nullable=False, unique=True),
    Column("provider", String, nullable=False),
    Column("api_key_enc", LargeBinary, nullable=False),
    Column("api_secret_enc", LargeBinary, nullable=True),
)

signals_table = Table(
    "signals",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("signal_id", String, nullable=False, unique=True),
    Column("created_at", String, nullable=False),
    Column("payload", Text, nullable=False),
)

signal_outcomes_table = Table(
    "signal_outcomes",
    METADATA,
    Column("id", Integer, primary_key=True),
    Column("signal_id", String, nullable=False, unique=True),
    Column("symbol", String, nullable=False),
    Column("direction", String, nullable=False),
    Column("entry_price", Float, nullable=False),
    Column("sl_price", Float, nullable=False),
    Column("tp_price", Float, nullable=True),
    Column("confidence", Float, nullable=True),
    Column("opened_at", String, nullable=False),
    Column("outcome", String, nullable=False, default="PENDING"),
    Column("closed_at", String, nullable=True),
)

METADATA.create_all(ENGINE)


# ── Users ────────────────────────────────────────────────────────────────────

def store_user(user_id: str, password_hash: str, subscribed: int = 0,
               execution_enabled: int = 0, is_admin: int = 0):
    with ENGINE.begin() as conn:
        stmt = sqlite_insert(users_table).values(
            user_id=user_id,
            password_hash=password_hash,
            subscribed=subscribed,
            execution_enabled=execution_enabled,
            is_admin=is_admin,
        ).on_conflict_do_update(
            index_elements=["user_id"],
            set_=dict(
                password_hash=password_hash,
                subscribed=subscribed,
                execution_enabled=execution_enabled,
                is_admin=is_admin,
            ),
        )
        conn.execute(stmt)


def get_user(user_id: str) -> dict | None:
    with ENGINE.connect() as conn:
        row = conn.execute(
            select(users_table).where(users_table.c.user_id == user_id)
        ).first()
    if not row:
        return None
    return {
        "user_id": row.user_id,
        "password_hash": row.password_hash,
        "subscribed": bool(row.subscribed),
        "execution_enabled": bool(row.execution_enabled),
        "is_admin": bool(row.is_admin),
    }


# ── Broker credentials ────────────────────────────────────────────────────────

def store_broker_credential(user_id: str, provider: str, api_key: str,
                             api_secret: str | None = None):
    with ENGINE.begin() as conn:
        stmt = sqlite_insert(broker_table).values(
            user_id=user_id,
            provider=provider,
            api_key_enc=encrypt_secret(api_key),
            api_secret_enc=encrypt_secret(api_secret) if api_secret else b"",
        ).on_conflict_do_update(
            index_elements=["user_id"],
            set_=dict(
                provider=provider,
                api_key_enc=encrypt_secret(api_key),
                api_secret_enc=encrypt_secret(api_secret) if api_secret else b"",
            ),
        )
        conn.execute(stmt)


def get_broker_credential(user_id: str) -> dict | None:
    with ENGINE.connect() as conn:
        row = conn.execute(
            select(broker_table).where(broker_table.c.user_id == user_id)
        ).first()
    if not row:
        return None
    return {
        "user_id": row.user_id,
        "provider": row.provider,
        "api_key": decrypt_secret(row.api_key_enc),
        "api_secret": decrypt_secret(row.api_secret_enc) if row.api_secret_enc else "",
    }


# ── Signals ───────────────────────────────────────────────────────────────────

def store_signal(signal: dict):
    sid = signal.get("id") or "nosig"
    created_at = signal.get("timestamp_utc", "")
    with ENGINE.begin() as conn:
        stmt = sqlite_insert(signals_table).values(
            signal_id=sid,
            created_at=created_at,
            payload=json.dumps(signal),
        ).on_conflict_do_update(
            index_elements=["signal_id"],
            set_=dict(payload=json.dumps(signal), created_at=created_at),
        )
        conn.execute(stmt)


def get_latest_signal() -> dict | None:
    with ENGINE.connect() as conn:
        row = conn.execute(
            select(signals_table).order_by(signals_table.c.id.desc()).limit(1)
        ).first()
    if not row:
        return None
    return json.loads(row.payload)


# ── Signal Outcomes ───────────────────────────────────────────────────────────

def store_signal_outcome(signal: dict):
    """
    Store a new signal outcome record with PENDING status.
    signal must have: id, symbol, direction, entry_price, sl_price, tp_prices,
                      confidence_score, timestamp_utc
    """
    sid = signal.get("id")
    if not sid:
        return

    tp_price = signal.get("tp_prices", [None])[0] if signal.get("tp_prices") else None

    with ENGINE.begin() as conn:
        stmt = sqlite_insert(signal_outcomes_table).values(
            signal_id=sid,
            symbol=signal.get("symbol", "UNKNOWN"),
            direction=signal.get("direction", "UNKNOWN"),
            entry_price=float(signal.get("entry_price", 0.0)),
            sl_price=float(signal.get("sl_price", 0.0)),
            tp_price=float(tp_price) if tp_price is not None else None,
            confidence=float(signal.get("confidence_score", 0.0)),
            opened_at=signal.get("timestamp_utc", datetime.now(timezone.utc).isoformat()),
            outcome="PENDING",
            closed_at=None,
        ).on_conflict_do_update(
            index_elements=["signal_id"],
            set_=dict(
                symbol=signal.get("symbol", "UNKNOWN"),
                direction=signal.get("direction", "UNKNOWN"),
                entry_price=float(signal.get("entry_price", 0.0)),
                sl_price=float(signal.get("sl_price", 0.0)),
                tp_price=float(tp_price) if tp_price is not None else None,
                confidence=float(signal.get("confidence_score", 0.0)),
                opened_at=signal.get("timestamp_utc", datetime.now(timezone.utc).isoformat()),
            ),
        )
        conn.execute(stmt)


def update_signal_outcome(signal_id: str, outcome: str):
    """
    Update outcome for a signal. outcome must be 'WIN', 'LOSS', or 'EXPIRED'.
    """
    valid = {"WIN", "LOSS", "EXPIRED", "PENDING"}
    if outcome not in valid:
        raise ValueError(f"outcome must be one of {valid}, got {outcome!r}")

    closed_at = datetime.now(timezone.utc).isoformat() if outcome != "PENDING" else None

    with ENGINE.begin() as conn:
        conn.execute(
            signal_outcomes_table.update()
            .where(signal_outcomes_table.c.signal_id == signal_id)
            .values(outcome=outcome, closed_at=closed_at)
        )


def get_signal_stats(symbol: str | None = None, last_n: int = 50) -> dict:
    """
    Return win-rate statistics.
    Returns: {total, wins, losses, pending, win_rate}
    """
    with ENGINE.connect() as conn:
        query = select(signal_outcomes_table).order_by(
            signal_outcomes_table.c.id.desc()
        ).limit(last_n)
        if symbol:
            query = query.where(signal_outcomes_table.c.symbol == symbol.upper())
        rows = conn.execute(query).fetchall()

    total   = len(rows)
    wins    = sum(1 for r in rows if r.outcome == "WIN")
    losses  = sum(1 for r in rows if r.outcome == "LOSS")
    pending = sum(1 for r in rows if r.outcome == "PENDING")
    expired = sum(1 for r in rows if r.outcome == "EXPIRED")
    decided = wins + losses
    win_rate = round(wins / decided, 4) if decided > 0 else None

    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "pending": pending,
        "expired": expired,
        "win_rate": win_rate,
        "symbol": symbol,
        "last_n": last_n,
    }


def resolve_pending_outcomes(symbol: str, current_price: float):
    """
    Check all PENDING outcomes for symbol.
    Mark WIN if current_price crossed TP, LOSS if current_price crossed SL.
    Uses direction to determine which direction to check.
    """
    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(signal_outcomes_table).where(
                signal_outcomes_table.c.symbol == symbol.upper(),
                signal_outcomes_table.c.outcome == "PENDING",
            )
        ).fetchall()

    now = datetime.now(timezone.utc).isoformat()
    for row in rows:
        new_outcome = None
        direction  = row.direction
        entry      = row.entry_price
        sl         = row.sl_price
        tp         = row.tp_price

        if direction == "LONG":
            if tp is not None and current_price >= tp:
                new_outcome = "WIN"
            elif current_price <= sl:
                new_outcome = "LOSS"
        elif direction == "SHORT":
            if tp is not None and current_price <= tp:
                new_outcome = "WIN"
            elif current_price >= sl:
                new_outcome = "LOSS"

        if new_outcome:
            with ENGINE.begin() as conn:
                conn.execute(
                    signal_outcomes_table.update()
                    .where(signal_outcomes_table.c.signal_id == row.signal_id)
                    .values(outcome=new_outcome, closed_at=now)
                )
