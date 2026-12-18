from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TenantModel

EXPIRY = timedelta(hours=24)


class ImportBatch(TenantModel):
    class Kind(models.TextChoices):
        STUDENTS = "students", "Students"
        STAFF = "staff", "Staff"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for confirmation"
        RUNNING = "running", "Running"
        DONE = "done", "Imported"
        CANCELLED = "cancelled", "Cancelled"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    filename = models.CharField(max_length=150, blank=True)
    rows = models.JSONField(default=list)  # emptied once the batch is done or cancelled
    row_count = models.PositiveIntegerField(default=0)
    result = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def expired(self):
        return timezone.now() - self.created_at > EXPIRY