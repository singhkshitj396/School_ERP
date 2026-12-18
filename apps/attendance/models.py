from datetime import time

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TenantModel, TimeStampedModel


class AttendanceSettings(TimeStampedModel):
    class GeofenceMode(models.TextChoices):
        OFF = "off", "Off (no location check)"
        FLAG = "flag", "Flag punches outside campus"
        REJECT = "reject", "Reject punches outside campus"

    school = models.OneToOneField(
        "tenants.School", on_delete=models.CASCADE, related_name="attendance_settings"
    )
    geofence_mode = models.CharField(
        max_length=10, choices=GeofenceMode.choices, default=GeofenceMode.FLAG
    )
    max_accuracy_m = models.PositiveIntegerField(
        default=100, help_text="Reject/flag GPS fixes less accurate than this (metres)."
    )
    duplicate_window_seconds = models.PositiveIntegerField(default=120)
    late_after = models.TimeField(default=time(9, 15))
    half_day_hours = models.FloatField(default=4.0, validators=[MinValueValidator(0)])

    class Meta:
        verbose_name_plural = "attendance settings"

    def __str__(self):
        return f"Attendance settings for {self.school}"


class CampusZone(TenantModel):
    name = models.CharField(max_length=100)
    latitude = models.FloatField(validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.FloatField(validators=[MinValueValidator(-180), MaxValueValidator(180)])
    radius_m = models.PositiveIntegerField(
        validators=[MinValueValidator(20), MaxValueValidator(5000)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class AttendancePunch(TenantModel):
    """Append-only. Corrections are new rows. Rejected attempts are kept for audit."""

    class PunchType(models.TextChoices):
        IN = "IN", "In"
        OUT = "OUT", "Out"

    class Method(models.TextChoices):
        MANUAL = "manual", "Manual"
        MOBILE = "mobile", "Mobile/web"
        FACE = "face", "Face"
        FINGERPRINT = "fingerprint", "Fingerprint"
        QR = "qr", "QR"

    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        FLAGGED = "flagged", "Flagged"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.PROTECT, related_name="+",
    )
    student = models.ForeignKey(
        "students.Student", null=True, blank=True,
        on_delete=models.PROTECT, related_name="+",
    )
    punch_type = models.CharField(max_length=3, choices=PunchType.choices)
    punched_at = models.DateTimeField(db_index=True)
    method = models.CharField(max_length=15, choices=Method.choices)
    device_ref = models.CharField(max_length=100, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    accuracy_m = models.FloatField(null=True, blank=True)
    verification_score = models.FloatField(null=True, blank=True)    
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACCEPTED)
    flag_reason = models.CharField(max_length=255, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-punched_at", "-id"]
        indexes = [models.Index(fields=["school", "user", "punched_at"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Attendance punches are immutable.")
        if bool(self.user_id) == bool(self.student_id):
            raise ValueError("A punch belongs to exactly one person (user or student).")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Attendance punches cannot be deleted.")


class StudentAttendanceMark(TenantModel):
    """Append-only. The latest row (highest id) for a student and date is current."""

    class Status(models.TextChoices):
        PRESENT = "present", "Present"
        ABSENT = "absent", "Absent"
        LATE = "late", "Late"
        LEAVE = "leave", "On leave"

    student = models.ForeignKey(
        "students.Student", on_delete=models.PROTECT, related_name="attendance_marks"
    )
    date = models.DateField(db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["school", "date", "student"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Attendance marks are immutable. Add a new mark instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Attendance marks cannot be deleted.")