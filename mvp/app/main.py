from contextlib import asynccontextmanager
from pathlib import Path

# Load .env before any os.getenv calls
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)
except ImportError:
    pass

from fastapi import FastAPI, Body, Request
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from .auth import create_access_token, decode_token, hash_password, verify_password
from .brokers import BrokerRegistry
from .data_provider import PollingCSVDataProvider
from .engine import SignalEngine
from .storage import (get_broker_credential, get_latest_signal, get_user,
                      store_broker_credential, store_signal, store_user,
                      get_signal_stats, store_signal_outcome, resolve_pending_outcomes)
from .signal_dispatch import (
    create_broadcast_signal, get_broadcast_signal, list_broadcast_signals,
    mark_signal_dispatched, add_subscriber, update_subscriber,
    remove_subscriber, delete_subscriber, list_subscribers,
    expire_subscribers, get_subscriber_stats, TIER_RATES,
    queue_signal_for_all_subscribers, get_pending_deliveries,
    mark_delivery_sent, mark_delivery_failed, get_delivery_stats,
)
from .notifiers import dispatch, get_telegram_updates, send_welcome, send_renewal_reminder, send_email
from .trade_monitor import (
    start_monitoring, list_active_trades, list_all_trades, check_trades,
)
from .payments import (
    initialize_transaction, verify_transaction,
    verify_webhook_signature, parse_webhook_payload, compute_expiry, PLANS,
)
from .ml_trainer import predict_win_prob, train_model, model_info
from .crypto_engine import analyze as crypto_analyze
from .llm_consensus import run_consensus, active_models as llm_active_models, model_roster as llm_model_roster
from .sentiment import get_sentiment
from .scanner import scan_once, get_watchlist_status, SCAN_INTERVAL_MINUTES, CRYPTO_WATCHLIST
from .multi_scanner import scan_all_assets, get_multi_watchlist_status
from .universal_analyzer import analyze as universal_analyze
from .asset_registry import ASSET_REGISTRY, active_assets, get_asset

# ── yfinance provider (optional) ───────────────────────────────────────────────
try:
    from .data_providers.yfinance_provider import YFinanceProvider, TICKER_MAP
    yf_provider = YFinanceProvider()
    _yf_available = True
except Exception:
    yf_provider = None
    _yf_available = False
    TICKER_MAP: dict[str, str] = {}

# ── Delivery scheduler ─────────────────────────────────────────────────────────

async def _process_delivery_queue():
    """Called every 60 s by APScheduler. Dispatches all due deliveries."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    pending = get_pending_deliveries(now)
    if not pending:
        return
    all_subs = {s["id"]: s for s in list_subscribers()}
    for job in pending:
        sub = all_subs.get(job["subscriber_id"])
        if sub is None:
            mark_delivery_failed(job["id"], "Subscriber not found")
            continue
        signal = get_broadcast_signal(job["signal_id"])
        if signal is None:
            mark_delivery_failed(job["id"], "Signal not found")
            continue
        ok, err = dispatch(sub["contact"], sub["channel"], signal)
        if ok:
            mark_delivery_sent(job["id"])
        else:
            mark_delivery_failed(job["id"], err)


def _run_trade_monitor():
    """Background job: check active trades against live prices, fire alerts."""
    import logging
    log = logging.getLogger("baye.monitor")
    try:
        events = check_trades()
        if events:
            log.info(f"[trade-monitor] {len(events)} alert(s) fired: {[e['event'] for e in events]}")
    except Exception as exc:
        log.error(f"[trade-monitor] Error: {exc}")


def _send_renewal_reminders():
    """Daily job: find subscribers expiring in 3 days and send renewal reminders."""
    import logging
    from datetime import datetime, timezone, timedelta
    log = logging.getLogger("baye.renewal")
    now = datetime.now(timezone.utc)
    threshold = now + timedelta(days=3)
    subs = list_subscribers(include_inactive=False)
    sent = 0
    for sub in subs:
        expires = sub.get("expires_at")
        if not expires:
            continue
        try:
            exp_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        except Exception:
            continue
        days_left = (exp_dt - now).days
        if 0 <= days_left <= 3:
            plan_label = sub.get("tier", "BASIC")
            name = sub.get("name") or "Subscriber"
            ok, err = send_renewal_reminder(
                contact=sub["contact"],
                channel=sub["channel"],
                name=name,
                plan_label=plan_label,
                days_left=days_left,
                expires_at=expires,
            )
            if ok:
                sent += 1
                log.info(f"[renewal] Reminder sent to {name} ({sub['contact']}), {days_left}d left")
            else:
                log.warning(f"[renewal] Failed for {name}: {err}")
    log.info(f"[renewal] Sent {sent} renewal reminder(s)")


def _run_auto_scanner():
    """
    Background job: full multi-asset scan (crypto + forex + stocks + commodities/indices).
    Runs in thread pool. Replaces the old crypto-only scan.
    """
    import concurrent.futures
    import logging
    log = logging.getLogger("baye.scanner")
    log.info("[auto-scan] Starting multi-asset scan cycle...")
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(scan_all_assets, True)
            fired = future.result(timeout=600)  # 10 min hard limit (more assets)
        if fired:
            classes = [s.get("asset_class", "?") for s in fired]
            log.info(f"[auto-scan] Fired {len(fired)} signal(s): "
                     f"{[s['symbol'] for s in fired]} classes={classes}")
        else:
            log.info("[auto-scan] No signals fired this cycle.")
    except Exception as exc:
        log.error(f"[auto-scan] Scan error: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        scheduler = AsyncIOScheduler()
        # Delivery queue processor — every 60s
        scheduler.add_job(_process_delivery_queue, "interval", seconds=60, id="delivery_queue")
        # Auto-expire check — once per hour
        scheduler.add_job(expire_subscribers, "interval", hours=1, id="expire_check")
        # Autonomous market scanner — every SCAN_INTERVAL_MINUTES
        scheduler.add_job(
            _run_auto_scanner,
            "interval",
            minutes=SCAN_INTERVAL_MINUTES,
            id="auto_scanner",
            max_instances=1,           # never run two scans simultaneously
            misfire_grace_time=120,
        )
        # Renewal reminder — daily at 09:00 UTC
        scheduler.add_job(_send_renewal_reminders, "cron", hour=9, minute=0, id="renewal_reminders")
        # Trade monitor — every 2 minutes
        scheduler.add_job(
            _run_trade_monitor, "interval", minutes=2,
            id="trade_monitor", max_instances=1, misfire_grace_time=60,
        )
        scheduler.start()
        import logging
        logging.getLogger("baye.scanner").setLevel(logging.INFO)
        logging.basicConfig(level=logging.INFO)
        yield
        scheduler.shutdown(wait=False)
    except ImportError:
        yield   # APScheduler optional


# ── App setup ──────────────────────────────────────────────────────────────────

limiter = Limiter(key_func=get_remote_address, default_limits=["200/minute"])
app = FastAPI(title="Eagles Den", version="2.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

_static_dir = Path(__file__).resolve().parent / "static"
_static_dir.mkdir(parents=True, exist_ok=True)
(_static_dir / "charts").mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

engine          = SignalEngine()
data_provider   = PollingCSVDataProvider()
broker_registry = BrokerRegistry()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _bearer_user(request: Request) -> dict | None:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    data = decode_token(auth.split(" ", 1)[1])
    if not data:
        return None
    return get_user(data.get("sub", ""))


def _norm_symbol(s: str) -> str:
    """Normalize Binance symbol: strip all non-alphanumeric chars, uppercase."""
    import re
    return re.sub(r"[^A-Za-z0-9]", "", s).upper()


# ── Core routes ────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}


@app.get("/", response_class=HTMLResponse)
def index():
    # Public landing page — marketing, signals feed, and subscription
    path = _static_dir / "landing.html"
    if path.exists():
        return HTMLResponse(content=path.read_text(), status_code=200)
    return RedirectResponse(url="/dashboard", status_code=302)


@app.get("/adam", response_class=HTMLResponse)
def adam_frontend():
    """Legacy ADAM FX public-facing frontend — accessible at /adam."""
    path = _static_dir / "index.html"
    if path.exists():
        return HTMLResponse(content=path.read_text(), status_code=200)
    return RedirectResponse(url="/dashboard", status_code=302)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    path = _static_dir / "signal_dashboard.html"
    if path.exists():
        return HTMLResponse(content=path.read_text(), status_code=200)
    return JSONResponse(content={"error": "dashboard not found"}, status_code=404)


# ── Legacy signal routes ───────────────────────────────────────────────────────

class RunRequest(BaseModel):
    symbol: str = "GBPUSD"
    timeframe: str = "1H"
    account_equity: float = 10000.0
    mode: str = "sample"
    demo_force: bool = False

    @field_validator("account_equity")
    @classmethod
    def equity_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("account_equity must be positive")
        return v


@app.post("/signals/run")
def run_signals(req: RunRequest = Body(...), request: Request = None):
    if req.mode == "live":
        user = _bearer_user(request) if request else None
        if user is None or not user.get("subscribed"):
            return JSONResponse(
                content={"error": "live mode requires a subscribed user with Bearer token"},
                status_code=403,
            )
        active_provider = yf_provider if _yf_available else data_provider
        signal = engine.run_on_live(
            active_provider, req.symbol, req.timeframe,
            req.account_equity, req.demo_force,
        )
    else:
        signal = engine.run_on_sample(req.account_equity, req.demo_force)

    if signal:
        store_signal(signal)
        if signal.get("direction"):
            store_signal_outcome(signal)
        if signal.get("entry_price") and req.symbol:
            try:
                resolve_pending_outcomes(req.symbol, signal["entry_price"])
            except Exception:
                pass
    return JSONResponse(content={"result": "ok", "signal": signal})


@app.get("/signals/latest")
def get_latest():
    signal = get_latest_signal()
    if signal is None:
        return JSONResponse(content={"error": "no signal yet"}, status_code=404)
    return JSONResponse(content=signal)


@app.get("/signals/stats")
def signals_stats(symbol: str = None, last_n: int = 50):
    stats = get_signal_stats(symbol=symbol, last_n=last_n)
    return JSONResponse(content=stats)


@app.get("/instruments")
def list_instruments():
    fx_instruments = [s for s in TICKER_MAP if not any(c in s for c in ("BTC", "ETH", "SOL", "XRP"))]
    crypto_instruments = [s for s in TICKER_MAP if any(c in s for c in ("BTC", "ETH", "SOL", "XRP"))]
    return JSONResponse(content={
        "fx": sorted(fx_instruments),
        "crypto": sorted(crypto_instruments),
        "all": sorted(TICKER_MAP.keys()),
        "yfinance_available": _yf_available,
    })


# ── Broker ─────────────────────────────────────────────────────────────────────

class BrokerRegisterRequest(BaseModel):
    provider: str
    api_key: str
    api_secret: str | None = None


@app.post("/brokers/register")
def register_broker(req: BrokerRegisterRequest, request: Request):
    user = _bearer_user(request)
    if user is None:
        return JSONResponse(content={"error": "Authorization Bearer token required"}, status_code=401)
    store_broker_credential(user["user_id"], req.provider, req.api_key, req.api_secret)
    return {"result": "ok"}


# ── Auth ───────────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    user_id: str
    password: str


@app.post("/auth/register")
@limiter.limit("60/minute")
def auth_register(request: Request, req: RegisterRequest):
    if get_user(req.user_id):
        return JSONResponse(content={"result": "ok"})
    store_user(req.user_id, hash_password(req.password))
    return {"result": "ok"}


class LoginRequest(BaseModel):
    user_id: str
    password: str


@app.post("/auth/login")
@limiter.limit("10/minute")
def auth_login(request: Request, req: LoginRequest):
    user = get_user(req.user_id)
    if not user or not verify_password(req.password, user["password_hash"]):
        return JSONResponse(content={"error": "invalid credentials"}, status_code=401)
    token = create_access_token(req.user_id, is_admin=user.get("is_admin", False))
    return {"access_token": token}


class SetFlagsRequest(BaseModel):
    subscribed: bool | None = None
    execution_enabled: bool | None = None


@app.post("/auth/set_flags")
def auth_set_flags(req: SetFlagsRequest, request: Request):
    user = _bearer_user(request)
    if user is None:
        return JSONResponse(content={"error": "Authorization Bearer token required"}, status_code=401)
    subscribed = int(req.subscribed) if req.subscribed is not None else int(user["subscribed"])
    exec_en = int(req.execution_enabled) if req.execution_enabled is not None else int(user["execution_enabled"])
    store_user(user["user_id"], user["password_hash"],
               subscribed=subscribed, execution_enabled=exec_en,
               is_admin=int(user.get("is_admin", False)))
    return {"result": "ok", "subscribed": bool(subscribed), "execution_enabled": bool(exec_en)}


@app.post("/execute/latest")
def execute_latest(request: Request):
    signal = get_latest_signal()
    if signal is None:
        return JSONResponse(content={"error": "no signal available"}, status_code=404)
    user = _bearer_user(request)
    if user is None:
        return JSONResponse(content={"error": "Authorization Bearer token required"}, status_code=401)
    if not user.get("execution_enabled"):
        return JSONResponse(content={"error": "execution not enabled for user"}, status_code=403)
    prov = broker_registry.get_provider_for_user(user["user_id"])
    if prov is None:
        return JSONResponse(content={"error": "no broker registered"}, status_code=400)
    return {"result": "ok", "execution": prov.execute_order(signal)}


# ── Broadcast Signals ──────────────────────────────────────────────────────────

class BroadcastSignalRequest(BaseModel):
    title: str
    asset: str
    direction: str           # BUY | SELL
    entry_price: float
    target: float
    stop_loss: float
    notes: str | None = None
    confidence: float = 0.0
    take_profit_1: float | None = None
    take_profit_2: float | None = None
    take_profit_3: float | None = None


@app.post("/broadcast/signal")
def post_broadcast_signal(req: BroadcastSignalRequest):
    asset = _norm_symbol(req.asset)
    win_prob = predict_win_prob(
        direction=req.direction,
        entry_price=req.entry_price,
        target=req.target,
        stop_loss=req.stop_loss,
        confidence=req.confidence,
    )
    sig_id = create_broadcast_signal(
        title=req.title, asset=asset, direction=req.direction,
        entry_price=req.entry_price, target=req.target, stop_loss=req.stop_loss,
        notes=req.notes, confidence=req.confidence,
        ml_win_prob=win_prob,
        take_profit_1=req.take_profit_1 or req.target,
        take_profit_2=req.take_profit_2,
        take_profit_3=req.take_profit_3,
    )
    queued = queue_signal_for_all_subscribers(sig_id)
    return JSONResponse(content={"signal_id": sig_id, "queued_for": queued, "ml_win_prob": win_prob})


@app.get("/broadcast/signals")
def get_broadcast_signals(limit: int = 50):
    return JSONResponse(content=list_broadcast_signals(limit=limit))


@app.get("/broadcast/signal/{signal_id}")
def get_broadcast_signal_by_id(signal_id: int):
    sig = get_broadcast_signal(signal_id)
    if sig is None:
        return JSONResponse(content={"detail": "Signal not found"}, status_code=404)
    return JSONResponse(content=sig)


class OutcomeRequest(BaseModel):
    outcome: str   # WIN | LOSS


@app.post("/broadcast/signal/{signal_id}/outcome")
def record_signal_outcome(signal_id: int, req: OutcomeRequest):
    from .signal_dispatch import record_signal_outcome as _record
    _record(signal_id, req.outcome.upper())
    result = train_model()
    return JSONResponse(content={"signal_id": signal_id, "outcome": req.outcome, "retrain": result})


@app.post("/broadcast/subscribers")
def add_subscriber_route(body: dict = Body(...)):
    sub_id = add_subscriber(
        contact=body["contact"],
        channel=body.get("channel", "whatsapp"),
        tier=body.get("tier", "FREE"),
        name=body.get("name"),
        phone=body.get("phone"),
        telegram_id=body.get("telegram_id"),
        expires_at=body.get("expires_at"),
        payment_status=body.get("payment_status"),
        notes=body.get("notes"),
    )
    return JSONResponse(content={"subscriber_id": sub_id})


@app.put("/broadcast/subscribers/{sub_id}")
def update_subscriber_route(sub_id: int, body: dict = Body(...)):
    ok = update_subscriber(sub_id, body)
    if not ok:
        return JSONResponse(content={"error": "Subscriber not found"}, status_code=404)
    return JSONResponse(content={"updated": sub_id})


@app.get("/broadcast/subscribers")
def get_subscribers(include_inactive: bool = False):
    return JSONResponse(content=list_subscribers(include_inactive=include_inactive))


@app.get("/broadcast/subscribers/stats")
def subscriber_stats():
    return JSONResponse(content=get_subscriber_stats())


@app.get("/broadcast/subscribers/export")
def export_subscribers():
    """Download subscriber list as CSV."""
    import csv, io
    from fastapi.responses import StreamingResponse
    subs = list_subscribers(include_inactive=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=[
        "id", "name", "contact", "channel", "phone", "telegram_id",
        "tier", "payment_status", "monthly_rate", "expires_at",
        "joined_at", "notes", "active"
    ])
    writer.writeheader()
    writer.writerows(subs)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=subscribers.csv"},
    )


@app.post("/broadcast/subscribers/expire-check")
def run_expire_check():
    expired = expire_subscribers()
    return JSONResponse(content={"expired_count": len(expired), "ids": expired})


@app.delete("/broadcast/subscribers/{sub_id}")
def remove_subscriber_route(sub_id: int, hard: bool = False):
    if hard:
        delete_subscriber(sub_id)
    else:
        remove_subscriber(sub_id)
    return JSONResponse(content={"deleted": sub_id})


# ── ML Model ───────────────────────────────────────────────────────────────────

@app.post("/ml/train")
def ml_train():
    result = train_model()
    return JSONResponse(content=result)


@app.get("/ml/info")
def ml_info():
    info = model_info()
    return JSONResponse(content=info)


@app.get("/ml/stats")
def ml_stats():
    """Combined stats for the AI Model dashboard: model info + win-rate + recent outcomes."""
    from .storage import signal_outcomes_table, ENGINE
    from sqlalchemy.sql import select

    info  = model_info()
    stats = get_signal_stats(last_n=100)

    with ENGINE.connect() as conn:
        rows = conn.execute(
            select(signal_outcomes_table)
            .order_by(signal_outcomes_table.c.id.desc())
            .limit(20)
        ).fetchall()

    recent = [
        {
            "id":         r.id,
            "signal_id":  r.signal_id,
            "symbol":     r.symbol,
            "direction":  r.direction,
            "outcome":    r.outcome,
            "confidence": r.confidence,
            "opened_at":  r.opened_at,
            "closed_at":  r.closed_at,
        }
        for r in rows
    ]

    return JSONResponse(content={"model": info, "stats": stats, "recent": recent})


@app.get("/ml/trade-ledger")
def ml_trade_ledger(limit: int = 100):
    """
    Full signal audit trail — joins broadcast_signals + signal_outcomes + monitored_trades.
    Each row shows: entry, TP1/2/3, SL, outcome, exit_level (which TP/SL hit),
    P&L%, duration, confidence, ML win_prob, synthetic flag.
    Allows the user to verify every WIN/LOSS is real.
    """
    from .storage import signal_outcomes_table, ENGINE
    from .signal_dispatch import broadcast_signals_table
    from .trade_monitor import monitored_trades_table
    from sqlalchemy.sql import select, text
    from datetime import datetime, timezone

    SEED_TIMESTAMP = "2026-03-31T22:52:08"  # batch seed closed_at

    with ENGINE.connect() as conn:
        outcomes = conn.execute(
            select(signal_outcomes_table)
            .order_by(signal_outcomes_table.c.id.desc())
            .limit(limit)
        ).fetchall()

        # Build lookup: signal_id → broadcast_signal row
        sig_ids = [r.signal_id for r in outcomes]
        sig_map = {}
        if sig_ids:
            try:
                bs_rows = conn.execute(
                    select(broadcast_signals_table).where(
                        broadcast_signals_table.c.id.in_(
                            [int(s) for s in sig_ids if str(s).isdigit()]
                        )
                    )
                ).fetchall()
                sig_map = {str(r.id): r for r in bs_rows}
            except Exception:
                pass

        # Build lookup: signal_id → monitored_trade
        mon_map = {}
        try:
            mon_rows = conn.execute(
                text("SELECT * FROM monitored_trades")
            ).fetchall()
            for m in mon_rows:
                mon_map[str(m.signal_id)] = dict(m._mapping)
        except Exception:
            pass

    ledger = []
    for r in outcomes:
        sid    = r.signal_id
        bs     = sig_map.get(str(sid))
        mon    = mon_map.get(str(sid))
        entry  = float(r.entry_price or 0)
        sl     = float(r.sl_price or 0)
        tp     = float(r.tp_price or 0)

        # Determine exit price and which level was hit
        exit_price = None
        exit_level = None
        if mon:
            status = mon.get("status", "ACTIVE")
            if status == "SL_HIT":
                exit_price = mon.get("sl")
                exit_level = "SL"
            elif status == "TP3_HIT":
                exit_price = mon.get("tp3")
                exit_level = "TP3"
            elif status == "TP2_HIT":
                exit_price = mon.get("tp2")
                exit_level = "TP2"
            elif status == "TP1_HIT":
                exit_price = mon.get("tp1")
                exit_level = "TP1"

        # Fallback: estimate exit from TP/SL in outcome row
        if exit_price is None and r.outcome in ("WIN", "LOSS"):
            if r.outcome == "WIN" and tp:
                exit_price = tp
                exit_level = "TP1 (est)"
            elif r.outcome == "LOSS" and sl:
                exit_price = sl
                exit_level = "SL (est)"

        # P&L %
        pnl_pct = None
        if entry and exit_price:
            direction = r.direction.upper()
            if direction in ("BUY", "LONG"):
                pnl_pct = round((exit_price - entry) / entry * 100, 3)
            else:
                pnl_pct = round((entry - exit_price) / entry * 100, 3)

        # Risk:Reward
        rr = None
        if entry and sl and tp:
            risk   = abs(entry - sl)
            reward = abs(tp - entry)
            rr = round(reward / risk, 2) if risk > 0 else None

        # Duration in minutes
        duration_min = None
        if r.opened_at and r.closed_at:
            try:
                t0 = datetime.fromisoformat(r.opened_at.replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(r.closed_at.replace("Z", "+00:00"))
                duration_min = round((t1 - t0).total_seconds() / 60)
            except Exception:
                pass

        # Synthetic flag — seeded outcomes have batch close timestamp
        is_synthetic = bool(
            r.closed_at and SEED_TIMESTAMP in r.closed_at
        ) if r.outcome in ("WIN", "LOSS") else False

        ledger.append({
            "id":           r.id,
            "signal_id":    sid,
            "symbol":       r.symbol,
            "direction":    r.direction,
            "asset_class":  getattr(bs, "asset_class", None) or "crypto",
            "entry_price":  entry,
            "sl":           sl,
            "tp1":          float(getattr(bs, "take_profit_1", None) or tp or 0) or None,
            "tp2":          float(getattr(bs, "take_profit_2", None) or 0) or None,
            "tp3":          float(getattr(bs, "take_profit_3", None) or 0) or None,
            "exit_price":   exit_price,
            "exit_level":   exit_level,
            "pnl_pct":      pnl_pct,
            "risk_reward":  rr,
            "confidence":   float(r.confidence or getattr(bs, "confidence", 0) or 0),
            "ml_win_prob":  float(getattr(bs, "ml_win_prob", None) or 0) or None,
            "outcome":      r.outcome,
            "monitor_status": mon.get("status") if mon else None,
            "tp1_hit":      bool(mon.get("tp1_hit")) if mon else None,
            "tp2_hit":      bool(mon.get("tp2_hit")) if mon else None,
            "opened_at":    r.opened_at,
            "closed_at":    r.closed_at,
            "duration_min": duration_min,
            "is_synthetic": is_synthetic,
            "notes":        getattr(bs, "notes", None),
        })

    # Summary stats
    real = [x for x in ledger if not x["is_synthetic"] and x["outcome"] in ("WIN","LOSS")]
    synth = [x for x in ledger if x["is_synthetic"]]
    real_wins = sum(1 for x in real if x["outcome"] == "WIN")
    real_losses = sum(1 for x in real if x["outcome"] == "LOSS")
    avg_win_pnl = round(sum(x["pnl_pct"] for x in real if x["outcome"]=="WIN" and x["pnl_pct"]) /
                        max(real_wins,1), 3) if real_wins else None
    avg_loss_pnl = round(sum(x["pnl_pct"] for x in real if x["outcome"]=="LOSS" and x["pnl_pct"]) /
                         max(real_losses,1), 3) if real_losses else None

    return JSONResponse(content={
        "ledger": ledger,
        "summary": {
            "total":            len(ledger),
            "real_resolved":    len(real),
            "synthetic":        len(synth),
            "real_wins":        real_wins,
            "real_losses":      real_losses,
            "real_win_rate":    round(real_wins/max(len(real),1), 4) if real else None,
            "avg_win_pnl_pct":  avg_win_pnl,
            "avg_loss_pnl_pct": avg_loss_pnl,
            "pending":          sum(1 for x in ledger if x["outcome"] == "PENDING"),
        }
    })


@app.get("/signals/performance")
def signals_performance():
    """
    Performance analytics: win rate by asset class, timeframe, confidence bucket.
    Powers the Performance analytics tab.
    """
    from .storage import signal_outcomes_table, ENGINE
    from .signal_dispatch import broadcast_signals_table
    from sqlalchemy.sql import select, text

    SEED_TS = "2026-03-31T22:52:08"

    with ENGINE.connect() as conn:
        outcomes = conn.execute(select(signal_outcomes_table)).fetchall()
        bs_rows  = conn.execute(select(broadcast_signals_table)).fetchall()

    bs_map = {str(r.id): r for r in bs_rows}

    resolved = []
    for r in outcomes:
        if r.outcome not in ("WIN", "LOSS"):
            continue
        is_synth = bool(r.closed_at and SEED_TS in r.closed_at)
        bs = bs_map.get(str(r.signal_id))
        interval = None
        if bs and bs.notes:
            import re
            m = re.search(r'\[([0-9]+[hmHMd])\]', bs.notes or "")
            interval = m.group(1) if m else None
        resolved.append({
            "symbol":     r.symbol,
            "direction":  r.direction,
            "outcome":    r.outcome,
            "confidence": float(r.confidence or 0),
            "interval":   interval,
            "asset_class": getattr(bs, "asset_class", "crypto") if bs else "crypto",
            "is_synthetic": is_synth,
        })

    def _bucket_conf(c):
        if c >= 80: return "80-100"
        if c >= 70: return "70-79"
        if c >= 60: return "60-69"
        return "<60"

    def _win_rate(items):
        w = sum(1 for x in items if x["outcome"]=="WIN")
        return round(w/len(items), 4) if items else None

    # By asset class
    from collections import defaultdict
    by_class = defaultdict(list)
    by_tf    = defaultdict(list)
    by_conf  = defaultdict(list)
    by_sym   = defaultdict(list)

    for x in resolved:
        by_class[x["asset_class"]].append(x)
        if x["interval"]: by_tf[x["interval"]].append(x)
        by_conf[_bucket_conf(x["confidence"])].append(x)
        by_sym[x["symbol"]].append(x)

    return JSONResponse(content={
        "total_resolved": len(resolved),
        "synthetic_count": sum(1 for x in resolved if x["is_synthetic"]),
        "real_count": sum(1 for x in resolved if not x["is_synthetic"]),
        "by_asset_class": {k: {"count": len(v), "win_rate": _win_rate(v)} for k,v in by_class.items()},
        "by_timeframe":   {k: {"count": len(v), "win_rate": _win_rate(v)} for k,v in by_tf.items()},
        "by_confidence":  {k: {"count": len(v), "win_rate": _win_rate(v)} for k,v in sorted(by_conf.items())},
        "by_symbol":      {k: {"count": len(v), "win_rate": _win_rate(v)}
                          for k,v in sorted(by_sym.items(), key=lambda x: -len(x[1]))[:15]},
    })


@app.post("/ml/seed")
def ml_seed():
    """Trigger synthetic seeding from broadcast_signals then retrain."""
    from .ml_trainer import seed_model
    seed = seed_model()
    result = train_model()
    return JSONResponse(content={"seed": seed, "train": result})


@app.get("/ml/prediction")
def ml_prediction(
    direction: str = "BUY",
    entry_price: float = 1.0,
    target: float = 1.1,
    stop_loss: float = 0.95,
    confidence: float = 60.0,
):
    prob = predict_win_prob(direction, entry_price, target, stop_loss, confidence)
    return JSONResponse(content={"win_prob": prob})


# ── Crypto Scanner (Binance live) ──────────────────────────────────────────────

@app.get("/analyze/{symbol}")
def analyze_symbol(
    symbol: str,
    interval: str = "1h",
    limit: int = 200,
    min_confidence: float = 60.0,
    auto_broadcast: bool = False,
):
    symbol = _norm_symbol(symbol)
    try:
        result = crypto_analyze(symbol, interval, limit, min_confidence)
    except Exception as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=400)

    if auto_broadcast and result.get("fired"):
        sig = result.get("signal", {})
        analysis = result.get("analysis", {})
        try:
            win_prob = predict_win_prob(
                direction=sig.get("direction", "BUY"),
                entry_price=sig.get("entry_price", 0),
                target=sig.get("take_profit_2") or sig.get("take_profit_1") or sig.get("entry_price", 0),
                stop_loss=sig.get("stop_loss", 0),
                confidence=analysis.get("confidence", 60),
            )
            sig_id = create_broadcast_signal(
                title=f"Auto-Scan {symbol} {sig.get('direction')}",
                asset=symbol,
                direction=sig.get("direction", "BUY"),
                entry_price=sig.get("entry_price", 0),
                target=sig.get("take_profit_2") or sig.get("take_profit_1", 0),
                stop_loss=sig.get("stop_loss", 0),
                notes=f"Auto-scan · conf={analysis.get('confidence', 0):.1f}%",
                confidence=analysis.get("confidence", 0),
                ml_win_prob=win_prob,
                take_profit_1=sig.get("take_profit_1"),
                take_profit_2=sig.get("take_profit_2"),
                take_profit_3=sig.get("take_profit_3"),
            )
            queue_signal_for_all_subscribers(sig_id)
            result["broadcast_signal_id"] = sig_id
        except Exception:
            pass

    return JSONResponse(content=result)


@app.get("/analyze/{symbol}/quick")
def analyze_quick(symbol: str, interval: str = "1h"):
    symbol = _norm_symbol(symbol)
    try:
        result = crypto_analyze(symbol, interval, limit=100, min_confidence=0)
        a = result.get("analysis", {})
        return JSONResponse(content={
            "symbol": symbol, "price": a.get("price"),
            "direction": a.get("direction"), "confidence": a.get("confidence"),
            "bull_score": a.get("bull_score"), "bear_score": a.get("bear_score"),
            "fired": result.get("fired"),
        })
    except Exception as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=400)


# ── LLM Consensus ──────────────────────────────────────────────────────────────

@app.get("/llm/models")
def llm_models():
    roster = llm_model_roster()
    active   = [m["name"] for m in roster if m["active"]]
    inactive = [m["name"] for m in roster if not m["active"]]
    return JSONResponse(content={
        "models":           roster,
        "active":           active,
        "inactive":         inactive,
        "total_configured": len(active),
    })


@app.get("/llm/analyze/{symbol}")
def llm_analyze(symbol: str, interval: str = "1h", min_confidence: float = 0):
    """Run technical analysis then query all LLMs for consensus verdict."""
    symbol = _norm_symbol(symbol)
    try:
        tech = crypto_analyze(symbol, interval, limit=200, min_confidence=min_confidence)
    except Exception as exc:
        return JSONResponse(content={"error": f"Technical analysis failed: {exc}"}, status_code=400)

    analysis = tech.get("analysis", {})
    try:
        llm_result = run_consensus(symbol, interval, analysis)
    except Exception as exc:
        return JSONResponse(content={"error": f"LLM consensus failed: {exc}"}, status_code=500)

    consensus = llm_result.get("consensus", {})
    tech_direction = analysis.get("direction", "HOLD")
    llm_direction  = consensus.get("verdict", "HOLD")
    tech_conf      = analysis.get("confidence", 0)
    llm_conf       = consensus.get("confidence", 0)

    if tech_direction == llm_direction:
        combined_conf      = round(tech_conf * 0.6 + llm_conf * 0.4, 1)
        combined_direction = tech_direction
        alignment          = "aligned"
    else:
        combined_conf      = round(max(tech_conf, llm_conf) * 0.6, 1)
        combined_direction = tech_direction if tech_conf >= llm_conf else llm_direction
        alignment          = "conflict"

    if combined_conf < 50:
        alignment = "llm_cautious"

    fired = combined_conf >= min_confidence and combined_direction != "HOLD"

    return JSONResponse(content={
        "symbol":               symbol,
        "interval":             interval,
        "fired":                fired,
        "combined_direction":   combined_direction,
        "combined_confidence":  combined_conf,
        "alignment":            alignment,
        "technical":            tech,
        "llm":                  llm_result,
    })


# ── Sentiment (Firecrawl) ──────────────────────────────────────────────────────

@app.get("/sentiment/{symbol}")
def sentiment_route(symbol: str):
    """Scrape market sentiment for a crypto symbol via Firecrawl (or direct fetch)."""
    symbol = _norm_symbol(symbol)
    try:
        result = get_sentiment(symbol)
    except Exception as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=500)
    return JSONResponse(content=result)


# ── Autonomous Scanner ─────────────────────────────────────────────────────────

@app.get("/scanner/status")
def scanner_status():
    """Return watchlist cooldown status and scanner config."""
    return JSONResponse(content={
        "scan_interval_minutes": SCAN_INTERVAL_MINUTES,
        "watchlist":             CRYPTO_WATCHLIST,
        "watchlist_count":       len(CRYPTO_WATCHLIST),
        "cooldown_status":       get_watchlist_status(),
    })


@app.post("/scanner/run")
def scanner_run_now(run_llm: bool = True):
    """Manually trigger one scan cycle (runs synchronously — may take ~2 min)."""
    import logging
    log = logging.getLogger("baye.scanner")
    fired = []
    errors = []
    try:
        fired = scan_once(run_llm=run_llm)
    except Exception as exc:
        errors.append(str(exc))
        log.error(f"[scanner/run] {exc}")
    return JSONResponse(content={
        "fired":  len(fired),
        "signals": fired,
        "errors":  errors,
    })


# ── Multi-asset endpoints ───────────────────────────────────────────────────────

@app.get("/scanner/multi/status")
def multi_scanner_status():
    """Return full multi-asset watchlist coverage + cooldown status."""
    return JSONResponse(content={
        "scan_interval_minutes": SCAN_INTERVAL_MINUTES,
        "coverage":              get_multi_watchlist_status(),
        "total_assets":          len(active_assets()),
    })


@app.post("/scanner/multi/run")
def multi_scanner_run_now(run_llm: bool = True):
    """
    Manually trigger a full multi-asset scan cycle
    (crypto + forex + stocks + commodities/indices).
    """
    import logging
    log = logging.getLogger("baye.multi_scanner")
    fired = []
    errors = []
    try:
        fired = scan_all_assets(run_llm=run_llm)
    except Exception as exc:
        errors.append(str(exc))
        log.error(f"[scanner/multi/run] {exc}")
    return JSONResponse(content={
        "fired":   len(fired),
        "signals": fired,
        "errors":  errors,
    })


@app.get("/analyze/universal/{symbol}")
def analyze_universal_symbol(
    symbol: str,
    interval: str = "1h",
    limit: int = 200,
    min_confidence: float = 60.0,
):
    """
    Analyze any symbol (crypto, forex, stock, commodity, index) using
    the universal analyzer. Returns the same format as /analyze/{symbol}.
    """
    symbol = symbol.upper()
    try:
        result = universal_analyze(symbol, interval=interval,
                                   limit=limit, min_confidence=min_confidence)
        return JSONResponse(content=result)
    except Exception as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=500)


@app.get("/assets")
def list_assets(asset_class: str = None):
    """Return the full asset registry (optionally filtered by asset_class)."""
    assets = active_assets()
    if asset_class:
        assets = [a for a in assets if a.get("asset_class") == asset_class.lower()]
    return JSONResponse(content={"assets": assets, "total": len(assets)})


# ── Telegram discovery & force-send ───────────────────────────────────────────

@app.get("/telegram/updates")
def telegram_updates():
    """Poll bot updates to discover who has messaged it (get chat IDs)."""
    updates = get_telegram_updates()
    return JSONResponse(content={"updates": updates, "count": len(updates)})


@app.post("/telegram/auto-subscribe")
def telegram_auto_subscribe(tier: str = "PAID"):
    """Auto-add all users who've messaged the bot as Telegram subscribers."""
    updates = get_telegram_updates()
    added = []
    for u in updates:
        if not u["chat_id"]:
            continue
        sub_id = add_subscriber(
            contact=u["chat_id"],
            channel="telegram",
            tier=tier.upper(),
            name=u.get("first_name") or u.get("username") or "Telegram User",
        )
        added.append({"chat_id": u["chat_id"], "name": u.get("first_name"), "sub_id": sub_id})
    return JSONResponse(content={"added": len(added), "subscribers": added})


@app.post("/broadcast/send-now/{signal_id}")
def force_send_signal(signal_id: int):
    """Immediately dispatch a signal to ALL active subscribers regardless of schedule."""
    from datetime import datetime, timezone
    signal = get_broadcast_signal(signal_id)
    if not signal:
        return JSONResponse(content={"error": "Signal not found"}, status_code=404)
    subs = list_subscribers()
    results = []
    for sub in subs:
        ok, err = dispatch(sub["contact"], sub["channel"], signal)
        results.append({"sub_id": sub["id"], "name": sub.get("name"), "ok": ok, "error": err})
        if ok:
            mark_signal_dispatched(signal_id)
    sent = sum(1 for r in results if r["ok"])
    return JSONResponse(content={"signal_id": signal_id, "sent": sent, "total": len(subs), "results": results})


# ── Paystack / Subscribe ───────────────────────────────────────────────────────

@app.get("/subscribe", response_class=HTMLResponse)
def subscribe_page():
    """Public Eagles Den subscription landing page."""
    path = _static_dir / "subscribe.html"
    if path.exists():
        return HTMLResponse(content=path.read_text(), status_code=200)
    return JSONResponse(content={"error": "subscribe.html not found"}, status_code=404)


class PaystackInitRequest(BaseModel):
    email: str
    plan: str
    name: str
    phone: str
    telegram: str = ""


@app.post("/paystack/initialize")
@limiter.limit("20/minute")
def paystack_initialize(request: Request, req: PaystackInitRequest):
    """Initialize a Paystack transaction, return access_code for frontend popup."""
    import os
    base_url = str(request.base_url).rstrip("/")
    callback_url = f"{base_url}/subscribe?payment=success"
    try:
        result = initialize_transaction(
            email=req.email,
            plan=req.plan,
            name=req.name,
            phone=req.phone,
            telegram=req.telegram,
            callback_url=callback_url,
        )
        plan_info = PLANS.get(req.plan.upper(), PLANS["BASIC"])
        return JSONResponse(content={
            "status":     True,
            "public_key": os.getenv("PAYSTACK_PUBLIC_KEY", ""),
            "amount":     plan_info["kobo"],
            **result,
        })
    except ValueError as exc:
        return JSONResponse(content={"status": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse(content={"status": False, "error": f"Payment initialization failed: {exc}"}, status_code=500)


@app.post("/paystack/verify")
@limiter.limit("20/minute")
def paystack_verify(request: Request, body: dict = Body(...)):
    """
    Verify a completed Paystack transaction by reference.
    On success: create subscriber, send welcome messages.
    """
    reference = body.get("reference", "")
    if not reference:
        return JSONResponse(content={"status": False, "error": "reference required"}, status_code=400)

    data = verify_transaction(reference)
    if not data:
        return JSONResponse(content={"status": False, "error": "Payment not verified"}, status_code=400)

    meta     = data.get("metadata", {})
    email    = data.get("customer", {}).get("email", "")
    name     = meta.get("name", email.split("@")[0] if email else "Subscriber")
    phone    = meta.get("phone", "")
    telegram = meta.get("telegram", "").lstrip("@")
    plan     = meta.get("plan", "BASIC").upper()

    plan_info  = PLANS.get(plan, PLANS["BASIC"])
    tier       = plan_info["tier"]
    expires_at = compute_expiry(plan)

    # Primary contact: telegram if provided, else phone/email
    if telegram:
        contact = telegram if telegram.isdigit() else telegram
        channel = "telegram"
    elif phone:
        contact = phone
        channel = "whatsapp"
    else:
        contact = email
        channel = "email"

    sub_id = add_subscriber(
        contact=contact,
        channel=channel,
        tier=tier,
        name=name,
        phone=phone,
        telegram_id=telegram if telegram else None,
        expires_at=expires_at,
        payment_status="ACTIVE",
        notes=f"Paystack ref={reference} plan={plan}",
    )

    # Send welcome messages
    label = plan_info["label"]
    results: dict = {}
    if telegram and telegram.isdigit():
        ok, err = send_welcome(telegram, "telegram", name, label, expires_at)
        results["telegram"] = "sent" if ok else err
    if phone:
        ok2, err2 = send_welcome(phone, "whatsapp", name, label, expires_at)
        results["whatsapp"] = "sent" if ok2 else err2

    return JSONResponse(content={
        "status":        True,
        "success":       True,
        "subscriber_id": sub_id,
        "tier":          tier,
        "plan":          plan,
        "expires_at":    expires_at,
        "welcome":       results,
    })


@app.post("/paystack/webhook")
async def paystack_webhook(request: Request):
    """
    Paystack webhook — receives charge.success events.
    Verifies HMAC-SHA512 signature before processing.
    """
    body = await request.body()
    signature = request.headers.get("x-paystack-signature", "")

    if not verify_webhook_signature(body, signature):
        return JSONResponse(content={"error": "Invalid signature"}, status_code=401)

    event, data = parse_webhook_payload(body)

    if event == "charge.success":
        meta     = data.get("metadata", {})
        email    = data.get("customer", {}).get("email", "")
        name     = meta.get("name", email.split("@")[0] if email else "Subscriber")
        phone    = meta.get("phone", "")
        telegram = meta.get("telegram", "").lstrip("@")
        plan     = meta.get("plan", "BASIC").upper()

        plan_info  = PLANS.get(plan, PLANS["BASIC"])
        tier       = plan_info["tier"]
        expires_at = compute_expiry(plan)

        if telegram and telegram.isdigit():
            contact, channel = telegram, "telegram"
        elif phone:
            contact, channel = phone, "whatsapp"
        else:
            contact, channel = email, "email"

        sub_id = add_subscriber(
            contact=contact,
            channel=channel,
            tier=tier,
            name=name,
            phone=phone,
            telegram_id=telegram if telegram else None,
            expires_at=expires_at,
            payment_status="ACTIVE",
            notes=f"Webhook ref={data.get('reference', '')} plan={plan}",
        )

        label = plan_info["label"]
        if telegram and telegram.isdigit():
            send_welcome(telegram, "telegram", name, label, expires_at)
        if phone:
            send_welcome(phone, "whatsapp", name, label, expires_at)

    return JSONResponse(content={"status": True})


# ── Trade Monitor ──────────────────────────────────────────────────────────────

@app.get("/monitor/trades")
def get_monitored_trades(active_only: bool = False):
    """List all trades being monitored (or only active ones)."""
    trades = list_active_trades() if active_only else list_all_trades()
    return JSONResponse(content=trades)


@app.post("/monitor/trades")
def add_monitored_trade(body: dict = Body(...)):
    """Manually register a signal for trade monitoring."""
    monitor_id = start_monitoring(
        signal_id=body.get("signal_id", 0),
        symbol=body["symbol"],
        direction=body["direction"],
        entry_price=float(body["entry_price"]),
        tp1=body.get("tp1") and float(body["tp1"]),
        tp2=body.get("tp2") and float(body["tp2"]),
        tp3=body.get("tp3") and float(body["tp3"]),
        sl=float(body["sl"]),
    )
    return JSONResponse(content={"monitor_id": monitor_id})


@app.post("/monitor/check-now")
def trigger_trade_check():
    """Manually trigger one trade monitor check cycle."""
    events = check_trades()
    return JSONResponse(content={"events": events, "count": len(events)})


@app.get("/monitor/live-pnl")
def monitor_live_pnl():
    """
    Fetch current prices for all ACTIVE monitored trades and compute
    unrealised P&L% for each. Powers the live P&L column in the dashboard.
    Returns list of {monitor_id, signal_id, symbol, direction,
                     entry_price, current_price, unrealised_pnl_pct,
                     sl, tp1, tp2, tp3, status}.
    """
    import httpx as _httpx
    trades = list_active_trades()  # already imported at top
    result = []

    for t in trades:
        sym       = t.get("symbol", "")
        direction = (t.get("direction") or "BUY").upper()
        entry     = float(t.get("entry_price") or 0)
        current_price = None

        # ── Crypto: Binance REST ──────────────────────────────────────────────
        if sym.endswith("USDT") or sym.endswith("BTC") or sym.endswith("ETH"):
            try:
                r = _httpx.get(
                    f"https://api.binance.com/api/v3/ticker/price?symbol={sym.upper()}",
                    timeout=4,
                )
                if r.status_code == 200:
                    current_price = float(r.json().get("price", 0))
            except Exception:
                pass

        # ── Non-crypto: yfinance ──────────────────────────────────────────────
        if current_price is None and _yf_available:
            try:
                from .data_providers.yfinance_provider import TICKER_MAP as _TM
                ticker = _TM.get(sym.upper())
                if ticker:
                    import yfinance as _yf
                    raw = _yf.download(ticker, period="1d", interval="5m",
                                       auto_adjust=True, progress=False)
                    if raw is not None and not raw.empty:
                        if hasattr(raw.columns, "get_level_values"):
                            raw.columns = raw.columns.get_level_values(0)
                        current_price = float(raw["Close"].iloc[-1])
            except Exception:
                pass

        unrealised_pnl_pct = None
        if entry and current_price:
            if direction in ("BUY", "LONG"):
                unrealised_pnl_pct = round((current_price - entry) / entry * 100, 3)
            else:
                unrealised_pnl_pct = round((entry - current_price) / entry * 100, 3)

        result.append({
            "monitor_id":           t.get("id"),
            "signal_id":            t.get("signal_id"),
            "symbol":               sym,
            "direction":            direction,
            "entry_price":          entry,
            "current_price":        current_price,
            "unrealised_pnl_pct":   unrealised_pnl_pct,
            "sl":                   t.get("sl"),
            "tp1":                  t.get("tp1"),
            "tp2":                  t.get("tp2"),
            "tp3":                  t.get("tp3"),
            "status":               t.get("status"),
            "started_at":           t.get("started_at"),
        })

    return JSONResponse(content=result)


@app.get("/signals/equity-curve")
def signals_equity_curve():
    """
    Returns chronological P&L data points for the equity curve chart.
    Only returns resolved (WIN/LOSS) real outcomes (non-synthetic).
    """
    from .storage import signal_outcomes_table, ENGINE
    from .signal_dispatch import broadcast_signals_table
    from sqlalchemy.sql import select

    SEED_TS = "2026-03-31T22:52:08"

    with ENGINE.connect() as conn:
        outcomes = conn.execute(
            select(signal_outcomes_table)
            .order_by(signal_outcomes_table.c.id.asc())
        ).fetchall()
        bs_rows  = conn.execute(select(broadcast_signals_table)).fetchall()

    bs_map = {str(r.id): r for r in bs_rows}

    from .trade_monitor import monitored_trades_table
    with ENGINE.connect() as conn:
        try:
            from sqlalchemy.sql import text as _text
            mon_rows = conn.execute(_text("SELECT * FROM monitored_trades")).fetchall()
            mon_map  = {str(m.signal_id): dict(m._mapping) for m in mon_rows}
        except Exception:
            mon_map = {}

    points = []
    cumulative = 0.0

    for r in outcomes:
        if r.outcome not in ("WIN", "LOSS"):
            continue
        is_synth = bool(r.closed_at and SEED_TS in r.closed_at)
        if is_synth:
            continue  # equity curve only shows real trades

        entry = float(r.entry_price or 0)
        sl    = float(r.sl_price or 0)
        tp    = float(r.tp_price or 0)
        mon   = mon_map.get(str(r.signal_id))

        exit_price = None
        if mon:
            st = mon.get("status", "")
            if st == "SL_HIT":   exit_price = mon.get("sl")
            elif st == "TP3_HIT": exit_price = mon.get("tp3")
            elif st == "TP2_HIT": exit_price = mon.get("tp2")
            elif st == "TP1_HIT": exit_price = mon.get("tp1")
        if exit_price is None:
            if r.outcome == "WIN" and tp:   exit_price = tp
            elif r.outcome == "LOSS" and sl: exit_price = sl

        pnl_pct = None
        if entry and exit_price:
            direction = (r.direction or "BUY").upper()
            if direction in ("BUY", "LONG"):
                pnl_pct = round((exit_price - entry) / entry * 100, 3)
            else:
                pnl_pct = round((entry - exit_price) / entry * 100, 3)

        if pnl_pct is None:
            pnl_pct = 1.0 if r.outcome == "WIN" else -1.0  # fallback estimate

        cumulative = round(cumulative + pnl_pct, 3)
        bs = bs_map.get(str(r.signal_id))

        points.append({
            "ts":          r.closed_at or r.opened_at or "",
            "symbol":      r.symbol,
            "direction":   r.direction,
            "outcome":     r.outcome,
            "pnl_pct":     pnl_pct,
            "cumulative":  cumulative,
            "confidence":  float(r.confidence or 0),
            "asset_class": getattr(bs, "asset_class", "crypto") if bs else "crypto",
        })

    return JSONResponse(content={"points": points, "final_pnl": cumulative})


# ── Email subscriber add ───────────────────────────────────────────────────────

@app.post("/broadcast/subscribers/email")
def add_email_subscriber(body: dict = Body(...)):
    """Add an email subscriber directly."""
    sub_id = add_subscriber(
        contact=body["email"],
        channel="email",
        tier=body.get("tier", "FREE"),
        name=body.get("name"),
        phone=body.get("phone"),
        telegram_id=body.get("telegram_id"),
        expires_at=body.get("expires_at"),
        payment_status=body.get("payment_status", "FREE"),
        notes=body.get("notes"),
    )
    return JSONResponse(content={"subscriber_id": sub_id, "channel": "email"})
