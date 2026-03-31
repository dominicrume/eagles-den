import requests
import pandas as pd
from typing import Optional


class OandaDataProvider:
    """Placeholder OANDA adapter. Requires API token and account. For PoC, this raises if no token.
    In production, implement streaming/pricing endpoints and normalize to OHLC.
    """

    def __init__(self, api_token: str = None):
        self.api_token = api_token

    def latest_ohlc(self, symbol: str, timeframe: str, lookback: int = 100) -> Optional[pd.DataFrame]:
        # For now, not implemented. Caller should use PollingCSVDataProvider for local testing.
        raise NotImplementedError("OANDA provider not configured in PoC")
