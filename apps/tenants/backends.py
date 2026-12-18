# apps/authentication/backends.py
import re
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend, BaseBackend
from django.db.models import Q
from core.permissions import ROLE_PERMISSIONS_MAP

User = get_user_model()

def normalize_phone_number(phone):
    if not phone: return ""
    digits = re.sub(r'\D', '', phone)
    if digits.startswith('91') and len(digits) > 10:
        digits = digits[2:]
    elif digits.startswith('0') and len(digits) > 10:
        digits = digits[1:]
    return digits


class MultiIdentifierAuthBackend(ModelBackend):
    def user_can_authenticate(self, user):
        is_active = super().user_can_authenticate(user)
        return is_active and not (hasattr(user, 'is_locked') and user.is_locked())

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get('email') or kwargs.get('phone_number')
        if not username or not password:
            return None

        identifier = username.strip()
        cleaned_phone = normalize_phone_number(identifier)

        query = Q(username__iexact=identifier) | Q(email__iexact=identifier)
        if cleaned_phone and len(cleaned_phone) >= 10:
            query |= Q(phone_number__endswith=cleaned_phone[-10:])

        try:
            user = User.objects.get(query)
        except User.DoesNotExist:
            User().set_password(password)
            return None
        except User.MultipleObjectsReturned:
            user = User.objects.filter(username__iexact=identifier).first()
            if not user: return None

        if not self.user_can_authenticate(user):
            return None

        if user.check_password(password):
            user.record_login_success()
            return user
        else:
            user.record_login_failure()
            return None


class RBACBackend(BaseBackend):
    def has_perm(self, user_obj, perm, obj=None):
        if not user_obj.is_authenticated: return False
        if user_obj.is_superuser or getattr(user_obj, 'role', '') == 'SUPER_ADMIN': return True
        role = getattr(user_obj, 'role', None)
        if not role: return False
        role_perms = ROLE_PERMISSIONS_MAP.get(role, [])
        if '*' in role_perms: return True
        perm_code = perm.split('.')[-1] if '.' in perm else perm
        return perm_code in role_perms or perm in role_perms