"""
Centralised configuration.
On first run (dev), generates .env with cryptographically secure secrets.
In production, all values MUST come from environment variables — startup fails otherwise.
"""
import os
import secrets
from pathlib import Path
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"


def _bootstrap():
    """Load existing .env or generate a fresh one for dev. Never overwrites."""
    if ENV_FILE.exists():
        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_FILE, override=False)
        except ImportError:
            pass
        return

    jwt_secret = secrets.token_hex(32)
    fernet_key = Fernet.generate_key().decode()
    with open(ENV_FILE, "w") as f:
        f.write(f"BFX_JWT_SECRET={jwt_secret}\n")
        f.write(f"BFX_SECRET_KEY={fernet_key}\n")
        f.write("BFX_ENV=development\n")

    os.environ.setdefault("BFX_JWT_SECRET", jwt_secret)
    os.environ.setdefault("BFX_SECRET_KEY", fernet_key)
    os.environ.setdefault("BFX_ENV", "development")
    print(f"[Eagles Den] Dev secrets generated → {ENV_FILE}")


_bootstrap()

ENV: str = os.environ.get("BFX_ENV", "development")
IS_PROD: bool = ENV == "production"
JWT_SECRET: str = os.environ.get("BFX_JWT_SECRET", "")
SECRET_KEY: str = os.environ.get("BFX_SECRET_KEY", "")

if IS_PROD:
    if not JWT_SECRET:
        raise RuntimeError("BFX_JWT_SECRET must be set in production")
    if not SECRET_KEY:
        raise RuntimeError("BFX_SECRET_KEY must be set in production")
