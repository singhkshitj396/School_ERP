import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings


def _fernet():
    raw = settings.FIELD_ENCRYPTION_KEY or settings.BIOMETRIC_KEY or settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(("field:" + raw).encode("utf-8")).digest())
    return Fernet(key)


def encrypt_text(value):
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(token):
    """Raises cryptography.fernet.InvalidToken for a wrong key or altered data."""
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")