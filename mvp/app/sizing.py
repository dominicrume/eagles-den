"""
Position sizing — supports FX (pip-based) and Crypto (unit-based).
All risk is expressed in account currency (GBP default).
"""
from __future__ import annotations


# Approximate GBP pip value per standard lot for common instruments
_GBP_PIP_VALUE: dict[str, float] = {
    "GBPUSD": 7.90,
    "EURUSD": 7.90,
    "EURGBP": 10.0,
    "GBPJPY": 10.0,
    "GBPAUD": 10.0,
    "GBPCAD": 10.0,
    "USDJPY": 7.90,
    "AUDUSD": 7.90,
    "USDCHF": 7.90,
}

_PIP_SIZE: dict[str, float] = {
    "GBPJPY": 0.01, "USDJPY": 0.01,
}

_CRYPTO = {"BTCGBP", "ETHGBP", "SOLGBP", "XRPGBP", "BTCUSD", "ETHUSD", "SOLUSD", "BTCUSDT"}
_CRYPTO_MIN_UNITS = 0.0001   # minimum position size for crypto


def compute_position_size(
    account_equity: float,
    entry_price: float,
    stop_price: float,
    symbol: str = "GBPUSD",
) -> dict:
    """
    Compute position size for FX and Crypto.
    - Fixed 1% equity risk per trade
    - FX: size in lots (1 lot = 100,000 units)
    - Crypto: size in base currency units
    Returns: {"lots": float, "risk_dollars": float, "instrument_type": str}
    """
    if account_equity <= 0 or entry_price <= 0 or stop_price <= 0:
        return {"lots": 0.0, "risk_dollars": 0.0, "instrument_type": "unknown"}

    risk_gbp = round(account_equity * 0.01, 2)
    stop_distance = round(abs(entry_price - stop_price), 5)

    sym = symbol.upper()

    # ── Crypto: size in base currency units ──────────────────────────────────
    if sym in _CRYPTO:
        if stop_distance <= 0:
            return {"lots": 0.0, "risk_dollars": 0.0, "instrument_type": "crypto"}
        units = risk_gbp / stop_distance
        units = max(_CRYPTO_MIN_UNITS, round(units, 6))
        return {"lots": units, "risk_dollars": risk_gbp, "instrument_type": "crypto"}

    # ── FX: size in standard lots ─────────────────────────────────────────────
    pip_size = _PIP_SIZE.get(sym, 0.0001)
    if stop_distance < pip_size / 2:
        return {"lots": 0.0, "risk_dollars": 0.0, "instrument_type": "fx"}

    stop_pips       = stop_distance / pip_size
    pip_value       = _GBP_PIP_VALUE.get(sym, 7.90)   # GBP per pip per standard lot
    loss_per_lot    = pip_value * stop_pips

    if loss_per_lot <= 0:
        return {"lots": 0.0, "risk_dollars": risk_gbp, "instrument_type": "fx"}

    lots = max(0.01, round(risk_gbp / loss_per_lot, 2))
    return {"lots": lots, "risk_dollars": risk_gbp, "instrument_type": "fx"}
