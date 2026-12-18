from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class Announcement(TenantModel):
    class Audience(models.TextChoices):
        PARENTS_ALL = "parents_all", "All parents"
        PARENTS_CLASS = "parents_class", "Parents of one class"
        STAFF_ALL = "staff_all", "All staff"

    title = models.CharField(max_length=150)
    body = models.TextField()
    audience = models.CharField(max_length=20, choices=Audience.choices)
    school_class = models.ForeignKey(
        "academics.SchoolClass", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    channels = models.JSONField(default=list)
    recipients_total = models.PositiveIntegerField(default=0)
    sent_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.school_id and self.school_class_id and self.school_class.school_id != self.school_id:
            raise ValueError("The class must belong to the same school.")
        super().save(*args, **kwargs)


class MessageLog(TenantModel):
    """Append-only record of every delivery attempt (including skipped ones)."""

    class Channel(models.TextChoices):
        INAPP = "inapp", "In-app"
        EMAIL = "email", "Email"
        SMS = "sms", "SMS"

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    class Purpose(models.TextChoices):
        ANNOUNCEMENT = "announcement", "Announcement"
        FEE_REMINDER = "fee_reminder", "Fee reminder"

    channel = models.CharField(max_length=10, choices=Channel.choices)
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    recipient_name = models.CharField(max_length=150)
    recipient_address = models.CharField(max_length=255, blank=True)
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, db_index=True)
    error = models.CharField(max_length=255, blank=True)
    ref = models.CharField(max_length=50, blank=True, db_index=True)
    announcement = models.ForeignKey(
        Announcement, null=True, blank=True, on_delete=models.SET_NULL, related_name="logs"
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["school", "purpose", "status", "created_at"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Message log entries are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Message log entries cannot be deleted.")


class Notification(TenantModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    title = models.CharField(max_length=150)
    body = models.TextField()
    read_at = models.DateTimeField(null=True, blank=True)
    announcement = models.ForeignKey(
        Announcement, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "read_at"])]

    def save(self, *args, **kwargs):
        if self.school_id and self.user.school_id != self.school_id:
            raise ValueError("The user must belong to the same school.")
        super().save(*args, **kwargs)