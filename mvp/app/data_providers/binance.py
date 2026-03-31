import requests
import pandas as pd
from typing import Optional


class BinanceDataProvider:
    """Fetch klines from Binance public API and normalize to OHLC dataframe.
    For simplicity this uses REST and returns the latest N candles for a symbol.
    symbol expected as 'BTCUSDT' or 'ETHUSDT'; timeframe like '1m','5m','1h','1d'.
    """

    BASE = "https://api.binance.com"

    def latest_ohlc(self, symbol: str, timeframe: str, lookback: int = 100) -> Optional[pd.DataFrame]:
        endpoint = f"/api/v3/klines"
        params = {"symbol": symbol.upper(), "interval": timeframe, "limit": lookback}
        resp = requests.get(self.BASE + endpoint, params=params, timeout=10)
        if resp.status_code != 200:
            return None
        data = resp.json()
        # kline format: [open_time, open, high, low, close, volume, ...]
        rows = []
        for item in data:
            rows.append({
                "time": pd.to_datetime(item[0], unit="ms"),
                "open": float(item[1]),
                "high": float(item[2]),
                "low": float(item[3]),
                "close": float(item[4]),
                "volume": float(item[5]),
            })
        df = pd.DataFrame(rows).sort_values("time").reset_index(drop=True)
        return df
