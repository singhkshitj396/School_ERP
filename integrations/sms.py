import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

from .base import NotConfigured


class SMSSendError(Exception):
    """The gateway refused the message or could not be reached.
    The text never contains URLs, keys or other configuration."""


class SMSGateway:
    """Interface every SMS provider adapter must implement."""

    def send(self, to, message):
        raise NotImplementedError


_PLACEHOLDER = re.compile(r"\{(to|message)\}")


def _fill(template, values, quote=False):
    """Single-pass substitution, so text inside a value is never substituted again."""
    def replace(match):
        value = values[match.group(1)]
        return urllib.parse.quote(value, safe="") if quote else value
    return _PLACEHOLDER.sub(replace, template)


class HTTPSMSGateway(SMSGateway):
    """
    Generic adapter for providers that accept a plain HTTP request.
    Placeholders {to} and {message} are replaced in the URL and in the parameter values.
    Success means an HTTP 2xx answer, plus an optional text that must appear in the body.
    """

    def __init__(self, *, url, method="GET", params=None, headers=None, body="form",
                 to_format="digits", country_code="+91", success_text="", timeout=8):
        self.url = url
        self.method = method
        self.params = params or {}
        self.headers = headers or {}
        self.body = body
        self.to_format = to_format
        self.country_code = country_code
        self.success_text = success_text
        self.timeout = timeout

    def format_number(self, number):
        digits = re.sub(r"\D", "", number or "")
        cc = re.sub(r"\D", "", self.country_code)
        if self.to_format == "national":
            return digits[-10:]
        if len(digits) == 10:
            digits = cc + digits
        return "+" + digits if self.to_format == "e164" else digits

    def send(self, to, message):
        values = {"to": self.format_number(to), "message": message}
        url = _fill(self.url, values, quote=True)
        params = {
            key: (_fill(value, values) if isinstance(value, str) else value)
            for key, value in self.params.items()
        }
        headers = dict(self.headers)
        data = None
        if self.method == "GET":
            if params:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        elif self.body == "json":
            data = json.dumps(params).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        else:
            data = urllib.parse.urlencode(params).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        request = urllib.request.Request(url, data=data, headers=headers, method=self.method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
                text = response.read(4096).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise SMSSendError(f"The SMS gateway returned HTTP {exc.code}.") from None
        except (urllib.error.URLError, OSError):
            raise SMSSendError("The SMS gateway could not be reached.") from None

        if not 200 <= status < 300:
            raise SMSSendError(f"The SMS gateway returned HTTP {status}.")
        if self.success_text and self.success_text not in text:
            raise SMSSendError("The SMS gateway did not confirm that the message was accepted.")


def _json_object(name):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        raise NotConfigured(f"{name} is not valid JSON.")
    if not isinstance(value, dict):
        raise NotConfigured(f"{name} must be a JSON object.")
    return value


def _http_gateway_from_env():
    url = os.environ.get("SMS_HTTP_URL", "").strip()
    if not url:
        raise NotConfigured("SMS_HTTP_URL is empty.")
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise NotConfigured("SMS_HTTP_URL must start with http:// or https://.")
    method = (os.environ.get("SMS_HTTP_METHOD", "").strip() or "GET").upper()
    if method not in ("GET", "POST"):
        raise NotConfigured("SMS_HTTP_METHOD must be GET or POST.")
    body = (os.environ.get("SMS_HTTP_BODY", "").strip() or "form").lower()
    if body not in ("form", "json"):
        raise NotConfigured("SMS_HTTP_BODY must be form or json.")
    to_format = (os.environ.get("SMS_HTTP_TO_FORMAT", "").strip() or "digits").lower()
    if to_format not in ("digits", "e164", "national"):
        raise NotConfigured("SMS_HTTP_TO_FORMAT must be digits, e164 or national.")
    params = _json_object("SMS_HTTP_PARAMS")
    headers = _json_object("SMS_HTTP_HEADERS")
    combined = url + json.dumps(params)
    if "{to}" not in combined or "{message}" not in combined:
        raise NotConfigured("The URL or SMS_HTTP_PARAMS must contain both {to} and {message}.")
    return HTTPSMSGateway(
        url=url, method=method, params=params, headers=headers, body=body,
        to_format=to_format,
        country_code=getattr(settings, "DEFAULT_COUNTRY_CODE", "+91"),
        success_text=os.environ.get("SMS_HTTP_SUCCESS_TEXT", "").strip(),
    )


def get_gateway():
    """
    Returns the configured SMS gateway, or raises NotConfigured.
    Never pretends a message was sent.
    """
    provider = os.environ.get("SMS_PROVIDER", "").strip().lower()
    if not provider:
        raise NotConfigured("No SMS provider configured (SMS_PROVIDER is empty).")
    if provider == "http":
        return _http_gateway_from_env()
    raise NotConfigured(
        f"SMS provider '{provider}' is not supported. Use SMS_PROVIDER=http with the SMS_HTTP_* settings."
    )