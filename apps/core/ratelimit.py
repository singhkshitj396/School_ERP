import fnmatch
import logging

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.urls import Resolver404, resolve

logger = logging.getLogger(__name__)
FAIL_STATUSES = (401, 403)


def client_ip(request):
    """The connecting address. Forwarded headers are used only for a configured number of trusted proxies."""
    address = request.META.get("REMOTE_ADDR", "") or "unknown"
    proxies = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
    if proxies > 0:
        parts = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if len(parts) >= proxies:
            return parts[-proxies]
    return address


def hit(key, window):
    if cache.add(key, 1, window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:                # the key expired between the two calls
        cache.set(key, 1, window)
        return 1


def url_label(path):
    try:
        match = resolve(path)
    except Resolver404:
        return ""
    return f"{match.namespace}:{match.url_name}" if match.namespace else (match.url_name or "")


class RateLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, "RATE_LIMIT_ENABLED", False):
            return self.get_response(request)
        label = url_label(request.path_info)
        rules = [r for r in settings.RATE_LIMITS
                 if request.method in r["methods"] and any(fnmatch.fnmatchcase(label, p) for p in r["urls"])]
        if not rules:
            return self.get_response(request)
        ip = client_ip(request)
        for rule in rules:
            key = f"rl:{rule['name']}:{ip}"
            if rule["mode"] == "all":
                if hit(key, rule["window"]) > rule["limit"]:
                    return self._blocked(rule, key, ip, label)
            elif cache.get(key, 0) >= rule["limit"]:
                return self._blocked(rule, key, ip, label)
        response = self.get_response(request)
        status = response.status_code
        for rule in rules:
            key = f"rl:{rule['name']}:{ip}"
            if rule["mode"] == "failures" and status in FAIL_STATUSES:
                hit(key, rule["window"])
            elif rule["mode"] == "no_redirect" and not (300 <= status < 400) and status != 429:
                hit(key, rule["window"])
        return response

    def _blocked(self, rule, key, ip, label):
        if cache.add(f"{key}:logged", 1, rule["window"]):
            logger.warning("Rate limit '%s' reached by %s on %s", rule["name"], ip, label)
        message = "Too many requests. Please wait a few minutes and try again."
        if label.startswith(("transport:api_", "biometrics:")):
            response = JsonResponse({"result": "error", "detail": message}, status=429)
        else:
            response = HttpResponse(message, status=429, content_type="text/plain; charset=utf-8")
        response["Retry-After"] = str(rule["window"])
        return response