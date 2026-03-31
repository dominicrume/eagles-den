from datetime import datetime, timedelta, timezone
import bcrypt
import jwt
from .config import JWT_SECRET

ALGO = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashv: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashv.encode())


def create_access_token(subject: str, expires_minutes: int = 60 * 24, is_admin: bool = False) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
        "admin": is_admin,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=ALGO)


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[ALGO])
    except Exception:
        return None
