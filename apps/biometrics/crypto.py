import base64
import hashlib
import json

from cryptography.fernet import Fernet
from django.conf import settings


def _fernet():
    raw = settings.BIOMETRIC_KEY or settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_vector(vector):
    return _fernet().encrypt(json.dumps(vector).encode("utf-8")).decode("ascii")


def decrypt_vector(token):
    """Raises cryptography.fernet.InvalidToken if the key is wrong or data was altered."""
    return json.loads(_fernet().decrypt(token.encode("ascii")).decode("utf-8"))