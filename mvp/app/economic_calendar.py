"""
economic_calendar.py — High-impact economic event awareness via Firecrawl.

Purpose (UNCOMMON ADVANTAGE):
  The #1 reason "perfect" technical signals fail is that a surprise macro event
  (NFP, FOMC, CPI, earnings) moves the market against the signal before the trade
  even starts. This module scrapes live economic calendars and BLOCKS signals for
  affected assets in the 30 minutes before and 15 minutes after a HIGH-impact event.

Pipeline:
  Firecrawl scrapes ForexFactory → clean JSON → match to asset pairs → block list

Usage in scanner.py:
  from .economic_calendar import is_blocked_by_calendar, fetch_calendar
  if is_blocked_by_calendar(symbol): continue  # skip — big event incoming

Also used as a signal tag: adds "⚠️ NFP in 2h" warning to signal notes.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

log = logging.getLogger("baye.calendar")

TIMEOUT = 20
_CACHE: dict = {}          # {date_str: [events]}
_CACHE_TTL = 3600          # 1 hour cache

# Map economic event keywords → affected FX pairs / asset symbols
_EVENT_ASSET_MAP: dict[str, list[str]] = {
    # USD events
    "nfp": ["EURUSD","GBPUSD","USDJPY","XAUUSD","XAGUSD","SP500","NASDAQ","DXY","BTCUSDT"],
    "non-farm payroll": ["EURUSD","GBPUSD","USDJPY","XAUUSD","SP500","NASDAQ","DXY"],
    "fomc": ["EURUSD","GBPUSD","USDJPY","XAUUSD","SP500","NASDAQ","DXY","BTCUSDT","ETHUSDT"],
    "federal reserve": ["EURUSD","GBPUSD","USDJPY","XAUUSD","SP500","NASDAQ","DXY"],
    "interest rate": ["EURUSD","GBPUSD","USDJPY","XAUUSD","SP500","NASDAQ","DXY"],
    "cpi": ["EURUSD","GBPUSD","USDJPY","XAUUSD","SP500","NASDAQ","DXY","BTCUSDT"],
    "ppi": ["EURUSD","GBPUSD","USDJPY","SP500","NASDAQ"],
    "gdp": ["EURUSD","GBPUSD","USDJPY","SP500","NASDAQ","DXY"],
    "unemployment": ["EURUSD","GBPUSD","USDJPY","SP500","NASDAQ"],
    "retail sales": ["EURUSD","GBPUSD","USDJPY","SP500"],
    "ism": ["EURUSD","GBPUSD","USDJPY","SP500","NASDAQ"],
    # EUR events
    "ecb": ["EURUSD","EURGBP","EURJPY"],
    "european central bank": ["EURUSD","EURGBP","EURJPY"],
    # GBP events
    "boe": ["GBPUSD","EURGBP","GBPJPY"],
    "bank of england": ["GBPUSD","EURGBP","GBPJPY"],
    # JPY events
    "boj": ["USDJPY","EURJPY","GBPJPY"],
    "bank of japan": ["USDJPY","EURJPY","GBPJPY"],
    # Gold / commodity
    "crude oil inventories": ["OIL","BRENT"],
    "opec": ["OIL","BRENT"],
    # Earnings
    "aapl": ["AAPL"],
    "apple": ["AAPL"],
    "tesla": ["TSLA"],
    "tsla": ["TSLA"],
    "nvidia": ["NVDA"],
    "nvda": ["NVDA"],
}

# Blocking windows
_PRE_EVENT_BLOCK_MIN  = 30   # block 30 min before event
_POST_EVENT_BLOCK_MIN = 15   # block 15 min after event


# ── Firecrawl scraper ─────────────────────────────────────────────────────────

def _scrape_url(url: str) -> str | None:
    """Scrape a URL via Firecrawl API. Returns markdown text."""
    key = os.getenv("FIRECRAWL_API_KEY", "")
    if not key:
        return None
    try:
        resp = httpx.post(
            "https://api.firecrawl.dev/v1/scrape",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "url": url,
                "formats": ["markdown"],
                "onlyMainContent": True,
                "timeout": 15000,
            },
            timeout=TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            return data.get("data", {}).get("markdown", "")
    except Exception as exc:
        log.debug(f"[calendar] Firecrawl scrape error: {exc}")
    return None


def _fallback_fetch(url: str) -> str | None:
    """Direct httpx GET fallback."""
    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; EaglesDen/1.0)"},
            follow_redirects=True,
            timeout=TIMEOUT,
        )
        if resp.status_code == 200:
            text = re.sub(r"<[^>]+>", " ", resp.text)
            return text[:8000]
    except Exception:
        pass
    return None


# ── Calendar sources ──────────────────────────────────────────────────────────

_SOURCES = [
    "https://www.forexfactory.com/calendar",
    "https://www.investing.com/economic-calendar/",
]


def fetch_calendar() -> list[dict]:
    """
    Fetch today's economic calendar events.
    Returns list of: {time_utc, event, impact, currency, affected_symbols}

    Events are scraped from ForexFactory/Investing.com via Firecrawl.
    Falls back to direct fetch if Firecrawl not available.
    """
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if today in _CACHE and (datetime.now(timezone.utc).timestamp() - _CACHE.get(f"{today}_ts", 0)) < _CACHE_TTL:
        return _CACHE[today]

    raw_text = ""
    for url in _SOURCES:
        text = _scrape_url(url)
        if not text:
            text = _fallback_fetch(url)
        if text:
            raw_text += " " + text
            break  # one source enough

    events = _parse_events(raw_text)
    _CACHE[today] = events
    _CACHE[f"{today}_ts"] = datetime.now(timezone.utc).timestamp()
    log.info(f"[calendar] Fetched {len(events)} events for {today}")
    return events


def _parse_events(text: str) -> list[dict]:
    """
    Parse economic events from scraped text.
    Looks for HIGH impact markers and time patterns.
    """
    events = []
    now_utc = datetime.now(timezone.utc)

    # Common high-impact event keywords
    high_impact_keywords = list(_EVENT_ASSET_MAP.keys())

    # Time pattern: "8:30am", "14:00", "2:00pm"
    time_pattern = re.compile(r'\b(\d{1,2}):(\d{2})\s*(am|pm|AM|PM)?\b')

    lines = text.split('\n')
    for line in lines:
        line_lower = line.lower()

        # Check if any high-impact keyword is in this line
        matched_kw = None
        for kw in high_impact_keywords:
            if kw in line_lower:
                matched_kw = kw
                break

        if not matched_kw:
            continue

        # Try to extract time
        time_match = time_pattern.search(line)
        event_time = None
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2))
            ampm = time_match.group(3)
            if ampm and ampm.lower() == "pm" and hour < 12:
                hour += 12
            elif ampm and ampm.lower() == "am" and hour == 12:
                hour = 0
            try:
                event_time = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
            except Exception:
                event_time = None

        # Determine impact level (high/medium/low)
        impact = "HIGH"  # conservative — assume high if matched

        # Determine affected symbols
        affected = _EVENT_ASSET_MAP.get(matched_kw, [])

        # Extract a clean event name (first 80 chars of line)
        clean = re.sub(r'\s+', ' ', line).strip()[:80]

        events.append({
            "event":            clean,
            "keyword":          matched_kw,
            "impact":           impact,
            "time_utc":         event_time.isoformat() if event_time else None,
            "affected_symbols": affected,
        })

    # Deduplicate by keyword
    seen = set()
    unique = []
    for e in events:
        if e["keyword"] not in seen:
            seen.add(e["keyword"])
            unique.append(e)

    return unique


# ── Blocking logic ─────────────────────────────────────────────────────────────

def is_blocked_by_calendar(symbol: str) -> tuple[bool, str | None]:
    """
    Returns (blocked: bool, reason: str | None).
    Blocked if a HIGH-impact event affecting this symbol fires within
    the next PRE_EVENT_BLOCK_MIN minutes, or fired in the last POST_EVENT_BLOCK_MIN.

    Does NOT raise — safe to call in scanner hot-loop.
    """
    try:
        events = fetch_calendar()
    except Exception as exc:
        log.debug(f"[calendar] fetch error: {exc}")
        return False, None

    now = datetime.now(timezone.utc)
    sym_upper = symbol.upper()

    for evt in events:
        if sym_upper not in [s.upper() for s in evt.get("affected_symbols", [])]:
            continue
        t_str = evt.get("time_utc")
        if not t_str:
            continue
        try:
            t = datetime.fromisoformat(t_str)
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
        except Exception:
            continue

        delta = (t - now).total_seconds() / 60  # minutes until event

        if -_POST_EVENT_BLOCK_MIN <= delta <= _PRE_EVENT_BLOCK_MIN:
            direction = "in" if delta > 0 else "ago"
            mins = abs(int(delta))
            reason = f"⚠️ {evt['event'][:50]} ({mins}min {direction})"
            log.info(f"[calendar] {sym_upper} BLOCKED — {reason}")
            return True, reason

    return False, None


def get_upcoming_events(symbol: str = None, hours_ahead: int = 24) -> list[dict]:
    """Return upcoming events for a symbol (or all) in the next N hours."""
    try:
        events = fetch_calendar()
    except Exception:
        return []

    now  = datetime.now(timezone.utc)
    cutoff = now + timedelta(hours=hours_ahead)
    result = []

    for evt in events:
        if symbol and symbol.upper() not in [s.upper() for s in evt.get("affected_symbols", [])]:
            continue
        t_str = evt.get("time_utc")
        if not t_str:
            result.append(evt)
            continue
        try:
            t = datetime.fromisoformat(t_str)
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            if now <= t <= cutoff:
                result.append(evt)
        except Exception:
            pass

    return result
