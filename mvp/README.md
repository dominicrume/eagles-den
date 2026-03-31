# BAYE FX MVP

Minimal MVP for BAYE FX signal engine.

What this contains
- FastAPI service implementing a small signal engine (FVG, Bollinger, RSI, MAs)
- 1% risk position-sizing implementation
- Sample EURUSD 1H data for local testing
- Simple endpoints to run the engine and fetch signals
- Unit tests

Quick start (macOS / zsh)

1) Create a Python 3.10+ virtualenv and activate it:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2) Run the API:

```bash
uvicorn app.main:app --reload --port 8000
```

3) Endpoints:
- GET /health
- POST /signals/run  -> runs engine on sample data and stores latest signal
- GET /signals/latest -> returns last generated signal JSON

Run tests:

```bash
pytest -q
```

Notes:
- This is a minimal, local PoC. Production requires: real market feeds, persistence, auth, subscription gating, secure key management, monitoring, and broker integration.
