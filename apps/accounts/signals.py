from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.audit.services import log
from apps.tenants.models import School


@receiver(user_logged_in)
def audit_login(sender, request, user, **kwargs):
    log("LOGIN", request=request, user=user, message="User signed in")


@receiver(user_logged_out)
def audit_logout(sender, request, user, **kwargs):
    if user is not None:
        log("LOGOUT", request=request, user=user, message="User signed out")


@receiver(user_login_failed)
def audit_login_failed(sender, credentials, request=None, **kwargs):
    ident = str(credentials.get("username") or "")[:150]
    log("LOGIN_FAILED", request=request, username=ident, message="Failed sign-in attempt")


# @receiver(post_save, sender=School)
# def create_roles_for_new_school(sender, instance, created, **kwargs):
#     if created:
#         from .services import create_default_roles
#         create_default_roles(instance)
@receiver(post_save, sender=School)
def create_roles_for_new_school(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        from .services import create_default_roles
        create_default_roles(instance)