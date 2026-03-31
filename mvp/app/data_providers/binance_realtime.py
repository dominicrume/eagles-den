"""
binance_realtime.py — Real-time OHLCV + ticker data from Binance public REST API.

No API key required for market data endpoints.
Supports any spot pair: BTCUSDT, ETHUSDT, SOLUSDT, EURUSDT, etc.

Interval map (Binance notation):
  1m 3m 5m 15m 30m 1h 2h 4h 6h 12h 1d 1w 1M
"""

from __future__ import annotations

import httpx

BINANCE_BASE = "https://api.binance.com"
TIMEOUT = 10


def _get(path: str, params: dict) -> dict | list:
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.get(BINANCE_BASE + path, params=params)
        resp.raise_for_status()
        return resp.json()


def get_klines(symbol: str, interval: str = "1h", limit: int = 200) -> list[dict]:
    """
    Fetch OHLCV candles from Binance.
    Returns list of dicts: {open_time, open, high, low, close, volume}
    """
    raw = _get("/api/v3/klines", {
        "symbol": symbol.upper(),
        "interval": interval,
        "limit": limit,
    })
    candles = []
    for k in raw:
        candles.append({
            "open_time":  int(k[0]),
            "open":       float(k[1]),
            "high":       float(k[2]),
            "low":        float(k[3]),
            "close":      float(k[4]),
            "volume":     float(k[5]),
            "close_time": int(k[6]),
        })
    return candles


def get_ticker(symbol: str) -> dict:
    """
    Fetch 24h ticker stats.
    Returns: {price, change_pct, high_24h, low_24h, volume, bid, ask}
    """
    data = _get("/api/v3/ticker/24hr", {"symbol": symbol.upper()})
    return {
        "price":      float(data["lastPrice"]),
        "change_pct": float(data["priceChangePercent"]),
        "high_24h":   float(data["highPrice"]),
        "low_24h":    float(data["lowPrice"]),
        "volume":     float(data["volume"]),
        "bid":        float(data["bidPrice"]),
        "ask":        float(data["askPrice"]),
    }


def get_orderbook_depth(symbol: str, levels: int = 10) -> dict:
    """Fetch best bid/ask depth — useful for S/R confirmation."""
    data = _get("/api/v3/depth", {"symbol": symbol.upper(), "limit": levels})
    bids = [(float(p), float(q)) for p, q in data["bids"]]
    asks = [(float(p), float(q)) for p, q in data["asks"]]
    return {
        "best_bid": bids[0][0] if bids else None,
        "best_ask": asks[0][0] if asks else None,
        "bid_wall": max(bids, key=lambda x: x[1]) if bids else None,
        "ask_wall": max(asks, key=lambda x: x[1]) if asks else None,
    }


def symbol_exists(symbol: str) -> bool:
    """Quick check — returns True if Binance knows the symbol."""
    try:
        _get("/api/v3/ticker/price", {"symbol": symbol.upper()})
        return True
    except Exception:
        return False
