from cryptography.fernet import Fernet, InvalidToken
from .config import SECRET_KEY

_FERNET = Fernet(SECRET_KEY.encode() if isinstance(SECRET_KEY, str) else SECRET_KEY)


def encrypt_secret(plaintext: str) -> bytes:
    if not plaintext:
        return b""
    return _FERNET.encrypt(plaintext.encode())


def decrypt_secret(token: bytes) -> str:
    if not token:
        return ""
    try:
        return _FERNET.decrypt(token).decode()
    except InvalidToken:
        return ""
