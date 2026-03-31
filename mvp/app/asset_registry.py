"""
asset_registry.py — Central asset configuration for the multi-asset signal platform.

Each asset entry defines:
  symbol      : canonical symbol used throughout the system
  display     : human-readable name
  asset_class : "crypto" | "forex" | "stock" | "commodity" | "index"
  provider    : "binance" | "yfinance"
  yf_symbol   : yfinance ticker (only for yfinance provider)
  pip_size    : smallest price movement (for SL/TP rounding)
  active      : whether this asset is included in auto-scans

This is the ONLY file that needs editing to add / remove assets.
All other modules read from here.
"""

from __future__ import annotations

from typing import TypedDict


class AssetConfig(TypedDict, total=False):
    symbol:      str
    display:     str
    asset_class: str   # crypto | forex | stock | commodity | index
    provider:    str   # binance | yfinance
    yf_symbol:   str   # yfinance ticker (ignored for binance assets)
    pip_size:    float
    active:      bool


# ── Registry ───────────────────────────────────────────────────────────────────
# Order matters: assets are scanned in this order.

ASSET_REGISTRY: list[AssetConfig] = [

    # ── Crypto (Binance real-time) ────────────────────────────────────────────
    {"symbol": "BTCUSDT",   "display": "Bitcoin",    "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.01,        "active": True},
    {"symbol": "ETHUSDT",   "display": "Ethereum",   "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.01,        "active": True},
    {"symbol": "SOLUSDT",   "display": "Solana",     "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.001,       "active": True},
    {"symbol": "XRPUSDT",   "display": "Ripple",     "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.0001,      "active": True},
    {"symbol": "BNBUSDT",   "display": "BNB",        "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.01,        "active": True},
    {"symbol": "DOGEUSDT",  "display": "Dogecoin",   "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.00001,     "active": True},
    {"symbol": "ADAUSDT",   "display": "Cardano",    "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.0001,      "active": True},
    {"symbol": "AVAXUSDT",  "display": "Avalanche",  "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.001,       "active": True},
    {"symbol": "LINKUSDT",  "display": "Chainlink",  "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.001,       "active": True},
    {"symbol": "INJUSDT",   "display": "Injective",  "asset_class": "crypto",
     "provider": "binance", "pip_size": 0.001,       "active": True},

    # ── Forex (yfinance) ──────────────────────────────────────────────────────
    {"symbol": "EURUSD",  "display": "EUR/USD",     "asset_class": "forex",
     "provider": "yfinance", "yf_symbol": "EURUSD=X", "pip_size": 0.0001, "active": True},
    {"symbol": "GBPUSD",  "display": "GBP/USD",     "asset_class": "forex",
     "provider": "yfinance", "yf_symbol": "GBPUSD=X", "pip_size": 0.0001, "active": True},
    {"symbol": "USDJPY",  "display": "USD/JPY",     "asset_class": "forex",
     "provider": "yfinance", "yf_symbol": "USDJPY=X", "pip_size": 0.01,   "active": True},
    {"symbol": "XAUUSD",  "display": "Gold/USD",    "asset_class": "forex",
     "provider": "yfinance", "yf_symbol": "GC=F",     "pip_size": 0.01,   "active": True},
    {"symbol": "XAGUSD",  "display": "Silver/USD",  "asset_class": "forex",
     "provider": "yfinance", "yf_symbol": "SI=F",     "pip_size": 0.001,  "active": True},

    # ── Stocks (yfinance) ─────────────────────────────────────────────────────
    {"symbol": "AAPL",    "display": "Apple",       "asset_class": "stock",
     "provider": "yfinance", "yf_symbol": "AAPL",     "pip_size": 0.01,   "active": True},
    {"symbol": "TSLA",    "display": "Tesla",       "asset_class": "stock",
     "provider": "yfinance", "yf_symbol": "TSLA",     "pip_size": 0.01,   "active": True},
    {"symbol": "NVDA",    "display": "NVIDIA",      "asset_class": "stock",
     "provider": "yfinance", "yf_symbol": "NVDA",     "pip_size": 0.01,   "active": True},

    # ── Commodities (yfinance futures) ────────────────────────────────────────
    {"symbol": "GOLD",    "display": "Gold Futures","asset_class": "commodity",
     "provider": "yfinance", "yf_symbol": "GC=F",     "pip_size": 0.01,   "active": True},
    {"symbol": "OIL",     "display": "Crude Oil",   "asset_class": "commodity",
     "provider": "yfinance", "yf_symbol": "CL=F",     "pip_size": 0.01,   "active": True},

    # ── Indices (yfinance) ────────────────────────────────────────────────────
    {"symbol": "SP500",   "display": "S&P 500",     "asset_class": "index",
     "provider": "yfinance", "yf_symbol": "^GSPC",    "pip_size": 0.01,   "active": True},
    {"symbol": "NASDAQ",  "display": "NASDAQ 100",  "asset_class": "index",
     "provider": "yfinance", "yf_symbol": "^IXIC",    "pip_size": 0.01,   "active": True},
    {"symbol": "DXY",     "display": "US Dollar Index", "asset_class": "index",
     "provider": "yfinance", "yf_symbol": "DX-Y.NYB", "pip_size": 0.001,  "active": True},
]

# ── Convenience lookups ────────────────────────────────────────────────────────

_BY_SYMBOL: dict[str, AssetConfig] = {a["symbol"].upper(): a for a in ASSET_REGISTRY}


def get_asset(symbol: str) -> AssetConfig | None:
    return _BY_SYMBOL.get(symbol.upper())


def get_by_class(asset_class: str) -> list[AssetConfig]:
    return [a for a in ASSET_REGISTRY if a["asset_class"] == asset_class]


def active_assets() -> list[AssetConfig]:
    return [a for a in ASSET_REGISTRY if a.get("active", True)]


def active_by_class(asset_class: str) -> list[AssetConfig]:
    return [a for a in active_assets() if a["asset_class"] == asset_class]


def resolve_asset_class(symbol: str) -> str:
    """Return asset_class for a symbol, defaulting to 'crypto' for unknown."""
    a = get_asset(symbol)
    if a:
        return a["asset_class"]
    # Heuristics for unlisted crypto
    if symbol.upper().endswith(("USDT", "BTC", "ETH", "BNB")):
        return "crypto"
    return "crypto"


# ── yfinance ticker resolution ─────────────────────────────────────────────────

def yf_ticker(symbol: str) -> str | None:
    """Return the yfinance ticker string for a symbol, or None."""
    a = get_asset(symbol)
    if a and a.get("provider") == "yfinance":
        return a.get("yf_symbol") or symbol
    return None
