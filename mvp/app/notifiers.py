"""
notifiers.py — WhatsApp (Twilio) and Telegram Bot message dispatch.

Required environment variables:
  TWILIO_ACCOUNT_SID  — Twilio account SID
  TWILIO_AUTH_TOKEN   — Twilio auth token
  TWILIO_WA_FROM      — Twilio WhatsApp sender, e.g. "whatsapp:+14155238886"
  TELEGRAM_BOT_TOKEN  — Telegram Bot API token from @BotFather

If credentials are missing the send function returns (False, "<reason>")
so the scheduler can mark the job FAILED without crashing.
"""

import os

import httpx

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_WA_FROM     = os.getenv("TWILIO_WA_FROM", "")   # e.g. whatsapp:+14155238886
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

_TIMEOUT = 15  # seconds


def _fmt_price(p) -> str:
    """Format price intelligently based on magnitude."""
    if p is None:
        return "—"
    p = float(p)
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.4f}"
    return f"{p:.6f}"


def _leverage_guidance(confidence: float) -> str:
    c = float(confidence or 0)
    if c >= 85:
        return "5–10x (High Confidence)"
    if c >= 70:
        return "3–5x (Moderate Confidence)"
    if c >= 60:
        return "2–3x (Entry Threshold)"
    return "1–2x (Caution — below threshold)"


def _format_signal(signal: dict) -> str:
    direction = signal.get("direction", "BUY").upper()
    asset     = signal.get("asset", "")
    title     = signal.get("title", f"{asset} {direction}")
    entry     = signal.get("entry_price", 0)
    sl        = signal.get("stop_loss", 0)
    tp1       = signal.get("take_profit_1") or signal.get("target")
    tp2       = signal.get("take_profit_2")
    tp3       = signal.get("take_profit_3")
    conf      = signal.get("confidence", 0) or 0
    prob      = signal.get("ml_win_prob")
    notes     = signal.get("notes", "")

    dir_emoji = "🟢" if direction == "BUY" else "🔴"
    bias_label = "LONG (Buy)" if direction == "BUY" else "SHORT (Sell)"

    # Risk calculations
    sl_pct = rr = ""
    try:
        e, s = float(entry), float(sl)
        risk = abs(e - s)
        sl_pct = f"{risk / e * 100:.1f}%" if e > 0 else ""
        if tp2:
            reward = abs(float(tp2) - e)
        elif tp1:
            reward = abs(float(tp1) - e)
        else:
            reward = 0
        if risk > 0:
            rr = f"{reward / risk:.1f}:1"
    except Exception:
        pass

    # Build TP lines
    tp_lines = ""
    if tp1:
        tp_lines += f"\n   TP1: {_fmt_price(tp1)}"
    if tp2:
        tp_lines += f"\n   TP2: {_fmt_price(tp2)}"
    if tp3:
        tp_lines += f"\n   TP3: {_fmt_price(tp3)}"
    if not tp_lines:
        tp_lines = f"\n   {_fmt_price(signal.get('target'))}"

    prob_line = f"\n🤖 AI Win Probability: *{prob * 100:.0f}%*" if prob is not None else ""
    conf_line = f"\n📊 Signal Confidence:  *{conf:.0f}%*" if conf else ""
    notes_line = f"\n📝 Notes: {notes}" if notes else ""

    return (
        f"{'━' * 30}\n"
        f"{dir_emoji} *EAGLES DEN SIGNAL*\n"
        f"{'━' * 30}\n"
        f"\n📌 *{title}*\n"
        f"\n🎯 *Trade Bias:*      {bias_label}"
        f"\n💱 *Asset / Pair:*   {asset}"
        f"\n\n🔵 *Precise Entry Zone*"
        f"\n   Entry: *{_fmt_price(entry)}*"
        f"\n\n🛑 *Smart Stop Loss* (Risk: {sl_pct})"
        f"\n   SL:    *{_fmt_price(sl)}*"
        f"\n\n✅ *3 Take Profit Targets*"
        f"{tp_lines}"
        f"\n\n📐 *Risk : Reward:*  {rr or '—'}"
        f"\n⚡ *Cross Leverage:* {_leverage_guidance(conf)}"
        f"\n💼 *Position Size:*  10–15% of portfolio"
        f"{conf_line}"
        f"{prob_line}"
        f"{notes_line}"
        f"\n\n🏦 *Exchanges:* Binance · Bybit · MEXC"
        f"\n{'━' * 30}"
        f"\n_Eagles Den — AI-powered crypto & FX signals · Entry, SL, 3 TPs_"
    )


# ── WhatsApp via Twilio ────────────────────────────────────────────────────────

def send_whatsapp(to_number: str, signal: dict) -> tuple[bool, str]:
    """
    Send signal via Twilio WhatsApp.
    to_number must be E.164 format, e.g. '+2349012345678'.
    Returns (success, error_message).
    """
    if not all([TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WA_FROM]):
        return False, "Twilio credentials not configured (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WA_FROM)"

    body = _format_signal(signal)
    url  = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Messages.json"

    try:
        resp = httpx.post(
            url,
            auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
            data={
                "From": TWILIO_WA_FROM if TWILIO_WA_FROM.startswith("whatsapp:") else f"whatsapp:{TWILIO_WA_FROM}",
                "To":   f"whatsapp:{to_number}" if not to_number.startswith("whatsapp:") else to_number,
                "Body": body,
            },
            timeout=_TIMEOUT,
        )
        if resp.status_code in (200, 201):
            return True, ""
        return False, f"HTTP {resp.status_code}: {resp.text[:300]}"
    except httpx.TimeoutException:
        return False, "Twilio request timed out"
    except Exception as exc:
        return False, str(exc)


# ── Telegram ───────────────────────────────────────────────────────────────────

def send_telegram(chat_id: str, signal: dict) -> tuple[bool, str]:
    """
    Send signal via Telegram Bot API.
    chat_id: numeric user/group ID as string, or @channel_username.
    Returns (success, error_message).
    """
    if not TELEGRAM_BOT_TOKEN:
        return False, "TELEGRAM_BOT_TOKEN not configured"

    text = _format_signal(signal)
    url  = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

    try:
        resp = httpx.post(
            url,
            json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
            timeout=_TIMEOUT,
        )
        data = resp.json()
        if data.get("ok"):
            return True, ""
        return False, str(data.get("description", "Unknown Telegram error"))
    except httpx.TimeoutException:
        return False, "Telegram request timed out"
    except Exception as exc:
        return False, str(exc)


# ── CallMeBot (free WhatsApp, no Twilio needed) ───────────────────────────────

CALLMEBOT_API_KEY = os.getenv("CALLMEBOT_API_KEY", "")

# ── SMTP Email ─────────────────────────────────────────────────────────────────
SMTP_HOST     = os.getenv("SMTP_HOST", "")
SMTP_PORT     = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER     = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM     = os.getenv("SMTP_FROM", SMTP_USER)


def send_email(to_email: str, signal: dict) -> tuple[bool, str]:
    """
    Send signal via SMTP email (SSL).
    Required env: SMTP_HOST, SMTP_USER, SMTP_PASSWORD
    Optional:     SMTP_PORT (default 465), SMTP_FROM
    Works with Gmail (use App Password), Zoho, SendGrid SMTP, etc.
    """
    if not all([SMTP_HOST, SMTP_USER, SMTP_PASSWORD]):
        return False, "SMTP credentials not configured (SMTP_HOST / SMTP_USER / SMTP_PASSWORD)"

    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    text_body = _format_signal(signal).replace("*", "").replace("_", "")
    direction = signal.get("direction", "BUY").upper()
    asset     = signal.get("asset", "")
    emoji     = "🟢" if direction == "BUY" else "🔴"
    conf      = signal.get("confidence", 0)

    html_body = f"""
    <html><body style="background:#04040d;color:#f0f0ff;font-family:Arial,sans-serif;padding:24px">
    <div style="max-width:560px;margin:0 auto;background:#0d0d1e;border-radius:12px;padding:24px;border:1px solid #2a2a50">
      <div style="text-align:center;margin-bottom:20px">
        <span style="font-size:36px">🦅</span>
        <h2 style="color:#d4a017;margin:8px 0">Eagles Den Signal</h2>
        <p style="color:#9090b8;font-size:13px">AI-powered crypto & FX signals from a 5-model consensus</p>
      </div>
      <div style="background:#131326;border-radius:8px;padding:16px;margin-bottom:16px;border-left:4px solid {'#2ecc71' if direction=='BUY' else '#e74c3c'}">
        <div style="font-size:22px;font-weight:800;color:{'#2ecc71' if direction=='BUY' else '#e74c3c'}">{emoji} {direction} — {asset}</div>
        <div style="color:#d4a017;font-size:13px;margin-top:4px">Signal Confidence: {conf:.0f}%</div>
      </div>
      <pre style="background:#080814;border-radius:8px;padding:16px;font-size:13px;color:#c0c0e0;overflow:auto;white-space:pre-wrap">{text_body}</pre>
      <div style="text-align:center;margin-top:20px;color:#5a5a80;font-size:11px">
        Eagles Den · AI-powered crypto &amp; FX signals · Entry, SL, 3 TPs<br/>
        <a href="http://localhost:8000/subscribe" style="color:#d4a017">Manage subscription</a>
      </div>
    </div>
    </body></html>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"{emoji} Eagles Den: {asset} {direction} Signal — {conf:.0f}% Confidence"
    msg["From"]    = f"Eagles Den <{SMTP_FROM}>"
    msg["To"]      = to_email
    msg.attach(MIMEText(text_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(SMTP_FROM, [to_email], msg.as_string())
        return True, ""
    except smtplib.SMTPAuthenticationError:
        return False, "SMTP authentication failed — check SMTP_USER / SMTP_PASSWORD"
    except Exception as exc:
        return False, str(exc)

def send_callmebot(phone: str, signal: dict) -> tuple[bool, str]:
    """
    Send via CallMeBot free WhatsApp API.
    phone: E.164 without '+', e.g. '447402830944'
    Requires CALLMEBOT_API_KEY — user registers at https://www.callmebot.com/blog/free-api-whatsapp-messages/
    """
    if not CALLMEBOT_API_KEY:
        return False, "CALLMEBOT_API_KEY not set (register free at callmebot.com)"
    # CallMeBot uses plain text (no Markdown)
    text = _format_signal(signal).replace("*", "").replace("_", "")
    phone_clean = phone.lstrip("+").replace(" ", "").replace("-", "")
    try:
        resp = httpx.get(
            "https://api.callmebot.com/whatsapp.php",
            params={"phone": phone_clean, "text": text, "apikey": CALLMEBOT_API_KEY},
            timeout=_TIMEOUT,
        )
        if resp.status_code == 200 and "Message queued" in resp.text:
            return True, ""
        return False, f"CallMeBot: {resp.text[:200]}"
    except httpx.TimeoutException:
        return False, "CallMeBot request timed out"
    except Exception as exc:
        return False, str(exc)


# ── Telegram: poll for new chat IDs ───────────────────────────────────────────

def get_telegram_updates() -> list[dict]:
    """
    Poll the bot's recent messages.
    Returns list of {chat_id, username, first_name, text} for any new messages.
    """
    if not TELEGRAM_BOT_TOKEN:
        return []
    try:
        resp = httpx.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
            params={"limit": 20, "timeout": 0},
            timeout=10,
        )
        data = resp.json()
        results = []
        for u in data.get("result", []):
            msg = u.get("message") or u.get("channel_post", {})
            chat = msg.get("chat", {})
            if chat.get("id"):
                results.append({
                    "chat_id":    str(chat["id"]),
                    "username":   chat.get("username", ""),
                    "first_name": chat.get("first_name", ""),
                    "text":       msg.get("text", ""),
                })
        return results
    except Exception:
        return []


# ── Welcome & Renewal Messages ────────────────────────────────────────────────

def _fmt_welcome(name: str, plan_label: str, expires_at: str) -> str:
    """Format welcome message for new subscribers."""
    try:
        from datetime import datetime
        exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        exp_str = exp.strftime("%d %B %Y")
    except Exception:
        exp_str = expires_at or "30 days from now"

    tier_perks = {
        "BASIC":  "• Real-time signals\n• Telegram delivery\n• 1h & 4h analysis",
        "PRO":    "• All BASIC features\n• 5-LLM consensus\n• Risk/reward levels\n• 3 Take-profit targets",
        "VIP":    "• All PRO features\n• AI win probability\n• Sentiment analysis\n• Priority alerts\n• VIP group access",
        "ANNUAL": "• Full VIP access for 12 months\n• Priority support\n• All future features",
    }
    perks = tier_perks.get(plan_label.upper(), "• Premium signals")

    return (
        f"{'🦅' * 10}\n"
        f"*Welcome to Eagles Den, {name}!* 🎉\n"
        f"{'🦅' * 10}\n\n"
        f"Your *{plan_label}* subscription is now *ACTIVE*.\n\n"
        f"✅ *Your Benefits:*\n{perks}\n\n"
        f"📅 *Subscription Valid Until:* {exp_str}\n\n"
        f"🚀 *What Happens Next?*\n"
        f"Our AI scanner runs 24/7, analysing 20+ crypto pairs.\n"
        f"When we spot a high-confidence trade, you'll be the first to know.\n\n"
        f"📲 *Stay Connected:*\n"
        f"Keep this chat active to receive your signals directly here.\n\n"
        f"{'━' * 30}\n"
        f"_Eagles Den — Your hedge fund analyst_\n"
        f"_Powered by 5-LLM AI Consensus_"
    )


def _fmt_renewal_reminder(name: str, plan_label: str, days_left: int, expires_at: str) -> str:
    """Format 3-day pre-expiry renewal reminder."""
    try:
        from datetime import datetime
        exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        exp_str = exp.strftime("%d %B %Y")
    except Exception:
        exp_str = expires_at or "soon"

    return (
        f"⚠️ *Eagles Den — Subscription Expiring Soon*\n"
        f"{'━' * 30}\n\n"
        f"Hi *{name}*, your *{plan_label}* subscription expires in "
        f"*{days_left} day{'s' if days_left != 1 else ''}* ({exp_str}).\n\n"
        f"🔄 *Renew now to keep receiving signals:*\n"
        f"👉 Visit your subscription page to renew.\n\n"
        f"Don't miss your next high-confidence trade signal!\n\n"
        f"{'━' * 30}\n"
        f"_Eagles Den — Your hedge fund analyst_"
    )


def send_welcome(contact: str, channel: str, name: str, plan_label: str, expires_at: str) -> tuple[bool, str]:
    """Send welcome message to a new subscriber via their preferred channel."""
    text = _fmt_welcome(name, plan_label, expires_at)
    # Build a fake "signal" dict so we can reuse the existing send functions
    # Actually we send raw text directly
    if channel == "telegram":
        if not TELEGRAM_BOT_TOKEN:
            return False, "TELEGRAM_BOT_TOKEN not configured"
        try:
            resp = httpx.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={"chat_id": contact, "text": text, "parse_mode": "Markdown"},
                timeout=_TIMEOUT,
            )
            data = resp.json()
            if data.get("ok"):
                return True, ""
            return False, str(data.get("description", "Unknown Telegram error"))
        except Exception as exc:
            return False, str(exc)
    elif channel == "whatsapp":
        plain = text.replace("*", "").replace("_", "")
        if all([TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WA_FROM]):
            url = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Messages.json"
            try:
                resp = httpx.post(
                    url,
                    auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
                    data={
                        "From": TWILIO_WA_FROM if TWILIO_WA_FROM.startswith("whatsapp:") else f"whatsapp:{TWILIO_WA_FROM}",
                        "To":   f"whatsapp:{contact}" if not contact.startswith("whatsapp:") else contact,
                        "Body": plain,
                    },
                    timeout=_TIMEOUT,
                )
                if resp.status_code in (200, 201):
                    return True, ""
            except Exception:
                pass
        if CALLMEBOT_API_KEY:
            phone_clean = contact.lstrip("+").replace(" ", "").replace("-", "")
            try:
                resp = httpx.get(
                    "https://api.callmebot.com/whatsapp.php",
                    params={"phone": phone_clean, "text": plain, "apikey": CALLMEBOT_API_KEY},
                    timeout=_TIMEOUT,
                )
                if resp.status_code == 200:
                    return True, ""
                return False, f"CallMeBot: {resp.text[:200]}"
            except Exception as exc:
                return False, str(exc)
        return False, "No WhatsApp delivery method configured"
    return False, f"Unknown channel: {channel!r}"


def send_renewal_reminder(contact: str, channel: str, name: str, plan_label: str, days_left: int, expires_at: str) -> tuple[bool, str]:
    """Send renewal reminder to a subscriber whose subscription is expiring soon."""
    text = _fmt_renewal_reminder(name, plan_label, days_left, expires_at)
    if channel == "telegram":
        if not TELEGRAM_BOT_TOKEN:
            return False, "TELEGRAM_BOT_TOKEN not configured"
        try:
            resp = httpx.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={"chat_id": contact, "text": text, "parse_mode": "Markdown"},
                timeout=_TIMEOUT,
            )
            data = resp.json()
            if data.get("ok"):
                return True, ""
            return False, str(data.get("description", "Unknown Telegram error"))
        except Exception as exc:
            return False, str(exc)
    elif channel in ("whatsapp", "callmebot"):
        plain = text.replace("*", "").replace("_", "")
        if channel == "callmebot" or CALLMEBOT_API_KEY:
            phone_clean = contact.lstrip("+").replace(" ", "").replace("-", "")
            try:
                resp = httpx.get(
                    "https://api.callmebot.com/whatsapp.php",
                    params={"phone": phone_clean, "text": plain, "apikey": CALLMEBOT_API_KEY},
                    timeout=_TIMEOUT,
                )
                if resp.status_code == 200:
                    return True, ""
            except Exception as exc:
                return False, str(exc)
        return False, "No WhatsApp delivery method configured"
    return False, f"Unknown channel: {channel!r}"


# ── Router ─────────────────────────────────────────────────────────────────────

def dispatch(contact: str, channel: str, signal: dict) -> tuple[bool, str]:
    """Dispatch to the correct channel. Tries callmebot fallback if whatsapp fails."""
    if channel == "whatsapp":
        ok, err = send_whatsapp(contact, signal)
        if not ok and CALLMEBOT_API_KEY:
            return send_callmebot(contact, signal)
        return ok, err
    if channel == "telegram":
        return send_telegram(contact, signal)
    if channel == "callmebot":
        return send_callmebot(contact, signal)
    if channel == "email":
        return send_email(contact, signal)
    return False, f"Unknown channel: {channel!r}"
