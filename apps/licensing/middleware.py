from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from apps.core.ratelimit import url_label

from . import services

EXEMPT = {
    "licensing:license", "licensing:redeem", "licensing:expired",
    "accounts:login", "accounts:logout", "accounts:otp_request", "accounts:otp_verify",
    "idcards:verify", "idcards:verify_photo", "certificates:verify", "healthz",
}


class LicenseEnforcementMiddleware:
    """When enabled, signed-in users of a school whose subscription (plus grace) has ended
    are limited to the license page. Superusers, public pages and token APIs are never blocked."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, "LICENSE_ENFORCEMENT", False):
            blocked = self._blocked(request)
            if blocked is not None:
                return blocked
        return self.get_response(request)

    def _blocked(self, request):
        user = getattr(request, "user", None)
        school = getattr(request, "school", None)
        if user is None or not user.is_authenticated or user.is_superuser or school is None:
            return None
        if services.subscription_state(school)["state"] != "expired":
            return None
        path = request.path_info
        if path.startswith((settings.STATIC_URL, getattr(settings, "MEDIA_URL", "/media/") or "/media/")):
            return None
        if url_label(path) in EXEMPT:
            return None
        if request.method not in ("GET", "HEAD"):
            return HttpResponse("The subscription of this school has expired.", status=403,
                                content_type="text/plain; charset=utf-8")
        target = "licensing:license" if user.has_erp_perm("settings.manage") else "licensing:expired"
        return redirect(reverse(target))