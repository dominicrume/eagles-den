from typing import Dict, Optional
from .storage import store_broker_credential, get_broker_credential
from .secrets import decrypt_secret


class MockProvider:
    def __init__(self, user_id: str, provider: str, api_key: str, api_secret: str | None = None):
        self.user_id = user_id
        self.provider = provider
        self.api_key = api_key
        self.api_secret = api_secret

    def execute_order(self, signal: Dict):
        # Simulate execution and return a mock execution receipt
        return {
            "user_id": self.user_id,
            "provider": self.provider,
            "order_id": f"mock-{signal['id']}",
            "status": "filled",
            "filled_price": signal.get("entry_price"),
        }


class BrokerRegistry:
    """Registry that persists credentials via storage and returns provider instances.
    Production: replace MockProvider with real broker clients that sign requests and place orders.
    """

    def register(self, user_id: str, provider: str, api_key: str, api_secret: str | None = None):
        store_broker_credential(user_id, provider, api_key, api_secret)

    def get_provider_for_user(self, user_id: str) -> Optional[MockProvider]:
        cred = get_broker_credential(user_id)
        if not cred:
            return None
        # if provider mentions binance, return BinanceTestnetClient if available
        prov_name = cred["provider"].lower()
        if "binance" in prov_name:
            try:
                from .brokers_binance import BinanceTestnetClient

                return BinanceTestnetClient(api_key=cred["api_key"], api_secret=cred.get("api_secret"))
            except Exception:
                return MockProvider(cred["user_id"], cred["provider"], cred["api_key"], cred.get("api_secret"))
        if "oanda" in prov_name:
            try:
                from .brokers_oanda import OandaDemoClient

                return OandaDemoClient(api_token=cred.get("api_key"), account_id=cred.get("api_secret"))
            except Exception:
                return MockProvider(cred["user_id"], cred["provider"], cred["api_key"], cred.get("api_secret"))
        return MockProvider(cred["user_id"], cred["provider"], cred["api_key"], cred.get("api_secret"))
