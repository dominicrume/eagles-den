"""
payments.py — Paystack payment integration for Eagles Den.

Flow:
  1. Frontend POSTs subscriber details to /paystack/initialize
  2. Backend calls Paystack API, returns access_code
  3. Frontend opens Paystack popup with access_code
  4. On success: Paystack fires webhook to /paystack/webhook
  5. Webhook verifies signature, creates subscriber, sends welcome messages

Required env vars:
  PAYSTACK_SECRET_KEY  — from dashboard.paystack.com/settings/developer
  PAYSTACK_PUBLIC_KEY  — from dashboard.paystack.com/settings/developer
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

PAYSTACK_SECRET = os.getenv("PAYSTACK_SECRET_KEY", "")
PAYSTACK_PUBLIC = os.getenv("PAYSTACK_PUBLIC_KEY", "")
_BASE            = "https://api.paystack.co"
_TIMEOUT         = 20

# ── Plan definitions ───────────────────────────────────────────────────────────

PLANS: dict[str, dict] = {
    "BASIC": {
        "tier":      "BASIC",
        "label":     "BASIC",
        "naira":     15_000,
        "kobo":      1_500_000,   # Paystack uses kobo (1 NGN = 100 kobo)
        "months":    1,
        "desc":      "Perfect for getting started",
        "features":  ["Real-time signals", "Telegram delivery", "1h & 4h analysis"],
    },
    "PRO": {
        "tier":      "PRO",
        "label":     "PRO",
        "naira":     35_000,
        "kobo":      3_500_000,
        "months":    1,
        "desc":      "Most popular — full suite",
        "features":  ["Everything in BASIC", "5-LLM consensus", "Risk/reward levels", "3 Take-profit targets"],
    },
    "VIP": {
        "tier":      "VIP",
        "label":     "VIP",
        "naira":     75_000,
        "kobo":      7_500_000,
        "months":    1,
        "desc":      "Maximum edge",
        "features":  ["Everything in PRO", "AI win probability", "Sentiment analysis", "Priority alerts", "VIP group access"],
    },
    "ANNUAL": {
        "tier":      "VIP",   # ANNUAL = VIP tier access
        "label":     "ANNUAL",
        "naira":     350_000,
        "kobo":      35_000_000,
        "months":    12,
        "desc":      "Best value — save ₦550,000",
        "features":  ["Full VIP for 12 months", "Biggest saving", "Priority support", "All future features"],
    },
}


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {PAYSTACK_SECRET}",
        "Content-Type":  "application/json",
    }


def initialize_transaction(
    email: str,
    plan: str,
    name: str,
    phone: str,
    telegram: str,
    callback_url: str,
) -> dict:
    """
    Create a Paystack transaction and return {access_code, reference, authorization_url}.
    Raises ValueError if plan unknown or API fails.
    """
    if not PAYSTACK_SECRET:
        raise ValueError("PAYSTACK_SECRET_KEY not configured")
    p = PLANS.get(plan.upper())
    if not p:
        raise ValueError(f"Unknown plan: {plan}")

    payload = {
        "email":        email,
        "amount":       p["kobo"],
        "currency":     "NGN",
        "callback_url": callback_url,
        "metadata": {
            "name":       name,
            "phone":      phone,
            "telegram":   telegram,
            "plan":       plan.upper(),
            "plan_label": p["label"],
        },
    }
    resp = httpx.post(f"{_BASE}/transaction/initialize", headers=_headers(), json=payload, timeout=_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("status"):
        raise ValueError(data.get("message", "Paystack initialization failed"))
    return {
        "access_code":       data["data"]["access_code"],
        "reference":         data["data"]["reference"],
        "authorization_url": data["data"]["authorization_url"],
    }


def verify_transaction(reference: str) -> dict | None:
    """
    Verify a transaction by reference. Returns transaction data or None if failed/not found.
    """
    if not PAYSTACK_SECRET:
        return None
    try:
        resp = httpx.get(f"{_BASE}/transaction/verify/{reference}", headers=_headers(), timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") and data["data"].get("status") == "success":
            return data["data"]
    except Exception:
        pass
    return None


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    """Verify Paystack webhook using HMAC-SHA512."""
    if not PAYSTACK_SECRET:
        return False
    computed = hmac.new(
        PAYSTACK_SECRET.encode("utf-8"),
        body,
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(computed, signature)


def compute_expiry(plan: str) -> str:
    """Return ISO UTC expiry datetime string for a given plan."""
    p = PLANS.get(plan.upper(), PLANS["BASIC"])
    expiry = datetime.now(timezone.utc) + timedelta(days=30 * p["months"])
    return expiry.isoformat()


def parse_webhook_payload(raw: bytes) -> tuple[str, dict]:
    """
    Parse Paystack webhook body.
    Returns (event_type, data_dict).
    """
    payload = json.loads(raw)
    return payload.get("event", ""), payload.get("data", {})
