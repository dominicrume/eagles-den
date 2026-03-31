import requests
from typing import Optional


class OandaDemoClient:
    """Minimal OANDA demo client. If api_token/account_id are not provided, falls back to mock behavior.
    For real usage, ensure you use OANDA practice endpoint and proper order parameters per their API.
    """

    def __init__(self, api_token: str = None, account_id: str = None):
        self.api_token = api_token
        self.account_id = account_id
        self.base = "https://api-fxpractice.oanda.com" if api_token and account_id else None

    def execute_order(self, signal: dict):
        # Mock if missing config
        if not (self.api_token and self.account_id and self.base):
            return {
                "order_id": f"mock-oanda-{signal['id']}",
                "status": "filled",
                "filled_price": signal.get("entry_price"),
            }

        # Construct a simple market order request for OANDA practice API
        url = f"{self.base}/v3/accounts/{self.account_id}/orders"
        side = "BUY" if signal.get("direction") == "LONG" else "SELL"
        units = int(max(1, signal.get("position_size_lots", 0) * 1000))
        body = {
            "order": {
                "units": str(units if side == "BUY" else -units),
                "instrument": signal.get("symbol", "EUR_USD").replace("/", "_"),
                "timeInForce": "FOK",
                "type": "MARKET",
                "positionFill": "DEFAULT",
            }
        }
        headers = {"Authorization": f"Bearer {self.api_token}", "Content-Type": "application/json"}
        try:
            resp = requests.post(url, json=body, headers=headers, timeout=10)
            if resp.status_code not in (200, 201):
                return {"error": "order failed", "status_code": resp.status_code, "body": resp.text}
            return resp.json()
        except Exception as exc:
            return {"error": "exception", "message": str(exc)}
