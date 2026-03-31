from pathlib import Path
import pandas as pd
from typing import Optional


class DataProvider:
    def latest_ohlc(self, symbol: str, timeframe: str, lookback: int = 100):
        raise NotImplementedError()


class PollingCSVDataProvider(DataProvider):
    """Simple CSV polling provider for local testing. Reads the sample CSV and returns the latest N rows.
    Replace with a real adapter for Polygon/OANDA/Binance to provide live data.
    """

    def __init__(self, csv_path: Optional[str] = None):
        if csv_path:
            self.path = Path(csv_path)
        else:
            pkg_root = Path(__file__).resolve().parents[1]
            self.path = pkg_root / "data" / "sample_eurusd_1h.csv"

    def latest_ohlc(self, symbol: str, timeframe: str, lookback: int = 100):
        if not self.path.exists():
            return None
        df = pd.read_csv(self.path, parse_dates=["time"]).sort_values("time")
        df = df.reset_index(drop=True)
        return df.tail(lookback)


# Convenience factory to create provider by name
def create_provider(name: str, **kwargs):
    name = name.lower()
    if name == "csv":
        return PollingCSVDataProvider(kwargs.get("csv_path"))
    if name == "binance":
        try:
            from .data_providers.binance import BinanceDataProvider

            return BinanceDataProvider()
        except Exception:
            return PollingCSVDataProvider()
    if name == "oanda":
        try:
            from .data_providers.oanda import OandaDataProvider

            return OandaDataProvider(kwargs.get("api_token"))
        except Exception:
            return PollingCSVDataProvider()
    # fallback
    return PollingCSVDataProvider()
