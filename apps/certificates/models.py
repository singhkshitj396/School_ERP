from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class Certificate(TenantModel):
    class Kind(models.TextChoices):
        BONAFIDE = "bonafide", "Bonafide certificate"
        CHARACTER = "character", "Character certificate"
        TRANSFER = "transfer", "Transfer certificate"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="certificates")
    serial_no = models.CharField(max_length=30)
    token = models.CharField(max_length=64, unique=True)
    issued_on = models.DateField()
    data = models.JSONField(default=dict)          # frozen copy of the student's details at issue time
    purpose = models.CharField(max_length=200, blank=True)
    conduct = models.CharField(max_length=20, blank=True)
    leaving_date = models.DateField(null=True, blank=True)
    leaving_reason = models.CharField(max_length=200, blank=True)
    remarks = models.CharField(max_length=255, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    copies_printed = models.PositiveSmallIntegerField(default=0)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "serial_no"], name="uniq_certificate_serial_per_school"),
        ]

    def __str__(self):
        return self.serial_no

    def save(self, *args, **kwargs):
        if self.school_id and self.student.school_id != self.school_id:
            raise ValueError("The student must belong to the same school.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Certificates cannot be deleted. Revoke them instead.")