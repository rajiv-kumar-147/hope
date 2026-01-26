"""Token vault helpers. Fernet key derived from SECRET_KEY (dev-safe).

In prod set a long random SECRET_KEY env var — tokens stay encrypted at rest.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    from app.core.config import get_settings

    digest = hashlib.sha256(get_settings().SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_str(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_str(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("cannot decrypt token (wrong SECRET_KEY?)") from exc
