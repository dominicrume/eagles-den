"""
sentiment.py — Market sentiment via Firecrawl web scraping.

Scrapes live crypto news/sentiment from public sources.
Returns a sentiment score and top headlines for a given asset.

Required env var: FIRECRAWL_API_KEY (optional — falls back to direct httpx fetch)
"""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

TIMEOUT = 15

_SOURCES = {
    "crypto_panic":   "https://cryptopanic.com/news/{symbol}/",
    "coindesk":       "https://www.coindesk.com/tag/{symbol}/",
    "cointelegraph":  "https://cointelegraph.com/tags/{symbol}",
}

# Positive/negative keyword sets for simple sentiment scoring
_BULLISH_KW = {
    "surge", "rally", "breakout", "bullish", "gain", "rise", "soar", "pump",
    "ath", "all-time high", "adoption", "launch", "partnership", "upgrade",
    "outperform", "moon", "buy", "support", "strong", "accumulate", "inflow",
}
_BEARISH_KW = {
    "crash", "drop", "fall", "bearish", "sell", "dump", "plunge", "decline",
    "ban", "hack", "exploit", "regulation", "warning", "risk", "short",
    "outflow", "fear", "loss", "liquidation", "correction", "weak",
}


def _score_text(text: str) -> float:
    """Return sentiment score [-1.0, +1.0] based on keyword frequency."""
    words = re.findall(r"[a-zA-Z\-]+", text.lower())
    bull = sum(1 for w in words if w in _BULLISH_KW)
    bear = sum(1 for w in words if w in _BEARISH_KW)
    total = bull + bear
    if total == 0:
        return 0.0
    return round((bull - bear) / total, 3)


def _fetch_with_firecrawl(url: str) -> str | None:
    """Use Firecrawl API to scrape a URL. Returns markdown text or None."""
    key = os.getenv("FIRECRAWL_API_KEY", "")
    if not key:
        return None
    try:
        resp = httpx.post(
            "https://api.firecrawl.dev/v1/scrape",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            timeout=TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            return data.get("data", {}).get("markdown", "")
    except Exception:
        pass
    return None


def _fetch_direct(url: str) -> str | None:
    """Fallback: plain httpx GET. Returns text or None."""
    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; BayeFX/1.0)"},
            follow_redirects=True,
            timeout=TIMEOUT,
        )
        if resp.status_code == 200:
            # Strip HTML tags
            text = re.sub(r"<[^>]+>", " ", resp.text)
            return text[:5000]
    except Exception:
        pass
    return None


def _extract_headlines(text: str, symbol: str, limit: int = 5) -> list[str]:
    """Extract short sentences mentioning the symbol as pseudo-headlines."""
    if not text:
        return []
    sym_lower = symbol.lower()
    sentences = re.split(r"[.!\n]", text)
    hits = []
    for s in sentences:
        s = s.strip()
        if sym_lower in s.lower() and 20 < len(s) < 200:
            hits.append(s)
            if len(hits) >= limit:
                break
    return hits


def get_sentiment(symbol: str) -> dict[str, Any]:
    """
    Fetch sentiment for a crypto symbol.
    Returns:
    {
      "symbol": str,
      "score":  float,   # -1.0 (very bearish) to +1.0 (very bullish)
      "label":  str,     # "BULLISH" | "BEARISH" | "NEUTRAL"
      "headlines": [str, ...],
      "sources_checked": int,
      "firecrawl_used": bool,
    }
    """
    # Normalize symbol: strip USDT/BUSD/USD suffix for news lookup
    base = re.sub(r"(USDT|BUSD|USD|BTC|ETH)$", "", symbol.upper()).lower()
    if not base:
        base = symbol.lower()

    all_text = ""
    sources_checked = 0
    firecrawl_used = False

    for name, url_tpl in _SOURCES.items():
        url = url_tpl.format(symbol=base)
        text = _fetch_with_firecrawl(url)
        if text:
            firecrawl_used = True
        else:
            text = _fetch_direct(url)
        if text:
            all_text += " " + text
            sources_checked += 1

    score = _score_text(all_text)
    headlines = _extract_headlines(all_text, base)

    if score > 0.1:
        label = "BULLISH"
    elif score < -0.1:
        label = "BEARISH"
    else:
        label = "NEUTRAL"

    return {
        "symbol":          symbol.upper(),
        "score":           score,
        "label":           label,
        "headlines":       headlines,
        "sources_checked": sources_checked,
        "firecrawl_used":  firecrawl_used,
    }
