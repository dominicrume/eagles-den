"""
yfinance data provider — fetches real OHLCV data for FX pairs and crypto.
No API key required.
"""
from __future__ import annotations
import logging
from pathlib import Path
from typing import Optional
import pandas as pd

logger = logging.getLogger(__name__)

# Map ADAM FX instrument codes → yfinance tickers
TICKER_MAP: dict[str, str] = {
    # ── FX ─────────────────────────────────────────────────────────
    "GBPUSD": "GBPUSD=X",
    "EURUSD": "EURUSD=X",
    "GBPJPY": "GBPJPY=X",
    "EURGBP": "EURGBP=X",
    "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X",
    "GBPAUD": "GBPAUD=X",
    "GBPCAD": "GBPCAD=X",
    "USDCHF": "USDCHF=X",
    # ── Crypto (GBP-quoted — UK default) ───────────────────────────
    "BTCGBP": "BTC-GBP",
    "ETHGBP": "ETH-GBP",
    "SOLGBP": "SOL-GBP",
    "XRPGBP": "XRP-GBP",
    # ── Crypto (USD-quoted) ─────────────────────────────────────────
    "BTCUSD": "BTC-USD",
    "ETHUSD": "ETH-USD",
    "SOLUSD": "SOL-USD",

    # ── Metals (CME Futures) ──────────────────────────────────────────
    "XAUUSD": "GC=F",
    "XAGUSD": "SI=F",
    "GOLD":   "GC=F",
    "OIL":    "CL=F",
    "BRENT":  "BZ=F",

    # ── US Stocks ─────────────────────────────────────────────────────
    "AAPL":   "AAPL",
    "TSLA":   "TSLA",
    "NVDA":   "NVDA",
    "MSFT":   "MSFT",
    "AMZN":   "AMZN",
    "GOOGL":  "GOOGL",
    "META":   "META",
    "SPY":    "SPY",

    # ── Indices ───────────────────────────────────────────────────────
    "SP500":  "^GSPC",
    "NASDAQ": "^IXIC",
    "DXY":    "DX-Y.NYB",
    "VIX":    "^VIX",
}

# Instruments that use percentage-based sizing (no pips)
CRYPTO_INSTRUMENTS = {"BTCGBP", "ETHGBP", "SOLGBP", "XRPGBP",
                      "BTCUSD", "ETHUSD", "SOLUSD"}

# Pip size per instrument
PIP_MAP: dict[str, float] = {
    "GBPUSD": 0.0001,
    "EURUSD": 0.0001,
    "EURGBP": 0.0001,
    "GBPAUD": 0.0001,
    "GBPCAD": 0.0001,
    "AUDUSD": 0.0001,
    "USDCHF": 0.0001,
    "GBPJPY": 0.01,
    "USDJPY": 0.01,
}

# Approximate GBP pip value per standard lot (1 lot = 100,000 units)
GBP_PIP_VALUE: dict[str, float] = {
    "GBPUSD": 7.90,   # $10 / 1.265 GBPUSD approx
    "EURUSD": 7.90,
    "EURGBP": 10.0,   # GBP pair — £10/pip exactly
    "GBPAUD": 10.0,
    "GBPCAD": 10.0,
    "GBPJPY": 10.0,
    "AUDUSD": 7.90,
    "USDJPY": 7.90,
    "USDCHF": 7.90,
}


# ── yfinance interval mappings ────────────────────────────────────────────────
_INTERVAL_MAP = {
    "1m":  "1m",
    "5m":  "5m",
    "15m": "15m",
    "30m": "30m",
    "1H":  "1h",
    "1h":  "1h",
    "4H":  "1h",    # yfinance has no 4H; caller should resample after fetch
    "1D":  "1d",
    "1d":  "1d",
}

_PERIOD_FOR_INTERVAL = {
    "1m":  "7d",
    "5m":  "60d",
    "15m": "60d",
    "30m": "60d",
    "1h":  "730d",
    "1d":  "5y",
}


class YFinanceProvider:
    """Fetches OHLCV from Yahoo Finance via yfinance. No API key needed."""

    def __init__(self):
        try:
            import yfinance as yf
            self._yf = yf
        except ImportError:
            raise RuntimeError("yfinance not installed — run: pip install yfinance")

    def latest_ohlc(self, symbol: str, timeframe: str = "1H",
                    lookback: int = 200) -> Optional[pd.DataFrame]:
        ticker_sym = TICKER_MAP.get(symbol.upper())
        if ticker_sym is None:
            logger.warning("Unknown symbol: %s", symbol)
            return None

        yf_interval = _INTERVAL_MAP.get(timeframe, "1h")
        period      = _PERIOD_FOR_INTERVAL.get(yf_interval, "60d")

        try:
            raw = self._yf.download(
                ticker_sym,
                period=period,
                interval=yf_interval,
                auto_adjust=True,
                progress=False,
            )
        except Exception as exc:
            logger.error("yfinance download error for %s: %s", symbol, exc)
            return None

        if raw is None or raw.empty:
            logger.warning("No data returned from yfinance for %s", symbol)
            return None

        # Flatten multi-level columns if present (yfinance >=0.2.x)
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)

        raw = raw.rename(columns={
            "Open": "open", "High": "high", "Low": "low",
            "Close": "close", "Volume": "volume",
        })
        raw.index.name = "time"
        df = raw[["open", "high", "low", "close", "volume"]].reset_index()
        df = df.dropna().sort_values("time").reset_index(drop=True)

        # Resample to 4H if requested
        if timeframe in ("4H", "4h"):
            df = _resample_4h(df)

        return df.tail(lookback).reset_index(drop=True)


def _resample_4h(df: pd.DataFrame) -> pd.DataFrame:
    """Resample 1H OHLCV DataFrame to 4H."""
    df = df.set_index("time")
    df.index = pd.to_datetime(df.index)
    agg = df.resample("4h").agg({
        "open":   "first",
        "high":   "max",
        "low":    "min",
        "close":  "last",
        "volume": "sum",
    }).dropna()
    return agg.reset_index()


def instrument_type(symbol: str) -> str:
    return "crypto" if symbol.upper() in CRYPTO_INSTRUMENTS else "fx"
