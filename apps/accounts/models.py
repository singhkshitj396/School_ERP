from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F
from django.utils import timezone

from apps.core.models import TenantModel, TimeStampedModel


class Role(TenantModel):
    """A per-school role holding a list of permission codenames ("*" = all)."""

    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50)
    permissions = models.JSONField(default=list, blank=True)
    is_system = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "code"], name="uniq_role_code_per_school"),
        ]

    def __str__(self):
        return self.name

    def allows(self, codename):
        return "*" in self.permissions or codename in self.permissions


class User(AbstractUser):
    school = models.ForeignKey(
        "tenants.School",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="users",
        help_text="Empty only for platform Super Admins.",
    )
    phone = models.CharField(
        max_length=15,
        unique=True,
        null=True,
        blank=True,
        validators=[RegexValidator(r"^\+?\d{10,15}$", "Enter a valid phone number.")],
    )
    role = models.ForeignKey(
        Role, null=True, blank=True, on_delete=models.SET_NULL, related_name="users"
    )
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.phone = self.phone or None
        super().save(*args, **kwargs)

    # --- RBAC ---------------------------------------------------------
    def has_erp_perm(self, codename):
        if not self.is_active:
            return False
        if self.is_superuser:
            return True
        role = self.role
        if role is None or role.school_id != self.school_id:
            return False
        return role.allows(codename)

    # --- lockout ------------------------------------------------------
    def is_locked(self):
        return self.locked_until is not None and self.locked_until > timezone.now()

    def register_failed_login(self, request=None):
        cls = type(self)
        cls.objects.filter(pk=self.pk).update(
            failed_login_count=F("failed_login_count") + 1
        )
        self.refresh_from_db(fields=["failed_login_count"])
        if self.failed_login_count >= settings.MAX_FAILED_LOGINS:
            until = timezone.now() + timedelta(minutes=settings.LOCKOUT_MINUTES)
            cls.objects.filter(pk=self.pk).update(locked_until=until, failed_login_count=0)
            self.locked_until = until
            self.failed_login_count = 0
            from apps.audit.services import log
            log("ACCOUNT_LOCKED", request=request, user=self,
                message=f"Locked for {settings.LOCKOUT_MINUTES} minutes after repeated failures")

    def reset_failed_logins(self):
        if self.failed_login_count or self.locked_until:
            type(self).objects.filter(pk=self.pk).update(
                failed_login_count=0, locked_until=None
            )
            self.failed_login_count = 0
            self.locked_until = None


class OneTimeCode(TimeStampedModel):
    CHANNEL_SMS = "sms"
    CHANNEL_EMAIL = "email"
    CHANNEL_CHOICES = [(CHANNEL_SMS, "SMS"), (CHANNEL_EMAIL, "Email")]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="otp_codes"
    )
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    code_hash = models.CharField(max_length=128)  # "salt$hmac"; the code itself is never stored
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "created_at"])]