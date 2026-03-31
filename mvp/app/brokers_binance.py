import time
import hmac
import hashlib
import requests
from urllib.parse import urlencode


class BinanceTestnetClient:
    """Minimal Binance testnet client for spot orders. If API keys not provided, falls back to mock execution.
    This client uses the Binance spot testnet base URL when provided.
    """

    def __init__(self, api_key: str = None, api_secret: str = None):
        self.api_key = api_key
        self.api_secret = api_secret
        self.base = "https://testnet.binance.vision" if api_key and api_secret else None

    def _sign(self, params: dict):
        query = urlencode(params)
        signature = hmac.new(self.api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        return query + "&signature=" + signature

    def execute_order(self, signal: dict):
        # If no keys, return mock
        if not (self.api_key and self.api_secret and self.base):
            return {
                "order_id": f"mock-binance-{signal['id']}",
                "status": "filled",
                "filled_price": signal.get("entry_price"),
            }

        # Simplified market order for spot
        endpoint = "/api/v3/order"
        url = self.base + endpoint
        side = "BUY" if signal['direction'] == 'LONG' else 'SELL'
        qty = signal.get('position_size_lots', 0)
        # Binance uses quantity in base asset; this is a simplification.
        params = {
            'symbol': signal['symbol'].upper(),
            'side': side,
            'type': 'MARKET',
            'timestamp': int(time.time() * 1000),
        }
        qs = self._sign(params)
        headers = {'X-MBX-APIKEY': self.api_key}
        resp = requests.post(url + "?" + qs, headers=headers, timeout=10)
        if resp.status_code != 200:
            return {'error': 'order failed', 'status_code': resp.status_code, 'body': resp.text}
        return resp.json()
