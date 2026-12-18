import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

BACKEND_PATH = "apps.accounts.backends.MultiIdentifierBackend"


def normalize_phone(value):
    return re.sub(r"[\s\-()]", "", value or "")


def phone_candidates(value):
    n = normalize_phone(value)
    cands = {n}
    cc = settings.DEFAULT_COUNTRY_CODE
    if n.isdigit() and len(n) == 10:
        cands.add(cc + n)
    if n.startswith(cc) and n[len(cc):].isdigit():
        cands.add(n[len(cc):])
    return cands


def find_user(identifier):
    """Find exactly one user by username, phone or email. Ambiguous -> None."""
    User = get_user_model()
    identifier = (identifier or "").strip()
    if not identifier:
        return None
    q = Q(username__iexact=identifier) | Q(phone__in=phone_candidates(identifier))
    if "@" in identifier:
        q |= Q(email__iexact=identifier)
    matches = list(User.objects.filter(q)[:2])
    return matches[0] if len(matches) == 1 else None


class MultiIdentifierBackend(ModelBackend):
    """Login with username OR phone OR email + password, with lockout."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if not username or password is None:
            return None

        user = find_user(username)
        if user is None:
            get_user_model()().set_password(password)  # equalise timing
            return None
        if user.is_locked():
            return None
        if user.check_password(password):
            if not self.user_can_authenticate(user):
                return None
            user.reset_failed_logins()
            return user
        user.register_failed_login(request=request)
        return None