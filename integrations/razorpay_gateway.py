import base64
import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.request

from .base import NotConfigured

API_BASE = "https://api.razorpay.com/v1"
_PAYMENT_ID = re.compile(r"^pay_[A-Za-z0-9]+$")


class GatewayError(Exception):
    """Razorpay refused the request or could not be reached.
    The text never contains keys, URLs or response bodies."""


def credentials():
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    if not key_id or not key_secret:
        raise NotConfigured("Razorpay keys are not configured.")
    return key_id, key_secret


def is_configured():
    try:
        credentials()
    except NotConfigured:
        return False
    return True


def mode():
    """'test', 'live', or '' when not configured."""
    try:
        key_id, _secret = credentials()
    except NotConfigured:
        return ""
    return "test" if key_id.startswith("rzp_test_") else "live"


def webhook_secret():
    return os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()


def _request(method, path, payload=None):
    key_id, key_secret = credentials()
    token = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": "Basic " + token, "Content-Type": "application/json"}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(API_BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read(65536)
    except urllib.error.HTTPError as exc:
        raise GatewayError(f"Razorpay returned HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError):
        raise GatewayError("Razorpay could not be reached.") from None
    try:
        result = json.loads(body.decode("utf-8"))
    except ValueError:
        raise GatewayError("Razorpay returned an unreadable answer.") from None
    if not isinstance(result, dict):
        raise GatewayError("Razorpay returned an unexpected answer.")
    return result


def create_order(*, amount_paise, receipt, notes=None):
    result = _request("POST", "/orders", {
        "amount": int(amount_paise), "currency": "INR",
        "receipt": str(receipt)[:40], "notes": notes or {},
    })
    if not result.get("id"):
        raise GatewayError("Razorpay did not return an order id.")
    return result


def fetch_payment(payment_id):
    if not _PAYMENT_ID.match(payment_id or ""):
        raise GatewayError("Invalid payment id.")
    return _request("GET", f"/payments/{payment_id}")


def _equal(expected, given):
    return hmac.compare_digest(expected.encode("utf-8"), (given or "").encode("utf-8", "ignore"))


def verify_checkout_signature(order_id, payment_id, signature, key_secret):
    message = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(key_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return _equal(expected, signature)


def verify_webhook_signature(raw_body, signature, secret):
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return _equal(expected, signature)