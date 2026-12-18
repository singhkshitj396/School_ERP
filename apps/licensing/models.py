from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TimeStampedModel
from apps.tenants.models import School, SubscriptionPlan


class License(TimeStampedModel):
    class Status(models.TextChoices):
        UNUSED = "unused", "Unused"
        REDEEMED = "redeemed", "Redeemed"
        REVOKED = "revoked", "Revoked"

    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    key_hint = models.CharField(max_length=4, editable=False)
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="licenses")
    duration_days = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
        help_text="How many days of subscription this key adds.")
    school = models.ForeignKey(
        School, null=True, blank=True, on_delete=models.PROTECT, related_name="licenses_reserved",
        help_text="Leave empty to let any school redeem the key.")
    redeem_by = models.DateField(null=True, blank=True, help_text="Last day the key can be redeemed.")
    note = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNUSED, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", editable=False)
    redeemed_school = models.ForeignKey(
        School, null=True, blank=True, on_delete=models.SET_NULL, related_name="licenses_redeemed",
        editable=False)
    redeemed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", editable=False)
    redeemed_at = models.DateTimeField(null=True, blank=True, editable=False)
    period_start = models.DateField(null=True, blank=True, editable=False)
    period_end = models.DateField(null=True, blank=True, editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)
    revoked_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.label

    @property
    def label(self):
        return f"ERP-...-{self.key_hint}"

    def delete(self, *args, **kwargs):
        raise ValueError("Licenses cannot be deleted. Revoke them instead.")