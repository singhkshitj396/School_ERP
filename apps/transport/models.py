from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.core.models import TenantModel


class Vehicle(TenantModel):
    reg_no = models.CharField(max_length=20)
    capacity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    insurance_expiry = models.DateField(null=True, blank=True)
    fitness_expiry = models.DateField(null=True, blank=True)
    permit_expiry = models.DateField(null=True, blank=True)
    puc_expiry = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    DOC_FIELDS = [("insurance_expiry", "Insurance"), ("fitness_expiry", "Fitness"),
                  ("permit_expiry", "Permit"), ("puc_expiry", "PUC")]

    class Meta:
        ordering = ["reg_no"]
        constraints = [
            models.UniqueConstraint(fields=["school", "reg_no"], name="uniq_vehicle_reg_per_school"),
        ]

    def __str__(self):
        return self.reg_no


class Route(TenantModel):
    name = models.CharField(max_length=100)
    vehicle = models.ForeignKey(Vehicle, null=True, blank=True, on_delete=models.SET_NULL, related_name="routes")
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="driven_routes"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_route_name_per_school"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.school_id:
            if self.vehicle_id and self.vehicle.school_id != self.school_id:
                raise ValueError("The vehicle must belong to the same school.")
            if self.driver_id and self.driver.school_id != self.school_id:
                raise ValueError("The driver must belong to the same school.")
        super().save(*args, **kwargs)


class Stop(TenantModel):
    route = models.ForeignKey(Route, on_delete=models.CASCADE, related_name="stops")
    name = models.CharField(max_length=100)
    order = models.PositiveSmallIntegerField()
    planned_time = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ["route_id", "order"]
        constraints = [
            models.UniqueConstraint(fields=["route", "order"], name="uniq_stop_order_per_route"),
        ]

    def __str__(self):
        return f"{self.route.name}: {self.name}"

    def save(self, *args, **kwargs):
        if self.school_id and self.route.school_id != self.school_id:
            raise ValueError("The route must belong to the same school.")
        super().save(*args, **kwargs)


class StudentTransport(TenantModel):
    student = models.OneToOneField("students.Student", on_delete=models.CASCADE, related_name="transport")
    stop = models.ForeignKey(Stop, on_delete=models.PROTECT, related_name="students")
    drop_stop = models.ForeignKey(
        Stop, null=True, blank=True, on_delete=models.PROTECT, related_name="drop_students"
    )

    def save(self, *args, **kwargs):
        if self.school_id and (self.student.school_id != self.school_id or self.stop.school_id != self.school_id):
            raise ValueError("Student and stop must belong to the same school.")
        if self.drop_stop_id and (self.drop_stop.school_id != self.school_id
                                  or self.drop_stop.route_id != self.stop.route_id):
            raise ValueError("The drop stop must be on the same route.")
        super().save(*args, **kwargs)
#    def save(self, *args, **kwargs):
#        if self.school_id and (self.student.school_id != self.school_id or self.stop.school_id != self.school_id):
#            raise ValueError("Student and stop must belong to the same school.")
#        super().save(*args, **kwargs)


class DriverToken(TenantModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="driver_tokens")
    token_hash = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.school_id and self.user.school_id != self.school_id:
            raise ValueError("The driver must belong to the same school.")
        super().save(*args, **kwargs)


class Trip(TenantModel):
    class Kind(models.TextChoices):
        MORNING = "morning", "Morning (to school)"
        AFTERNOON = "afternoon", "Afternoon (to home)"

    route = models.ForeignKey(Route, on_delete=models.PROTECT, related_name="trips")
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    date = models.DateField(db_index=True)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["route", "date", "kind"], name="uniq_trip_per_route_day_kind"),
        ]

    def save(self, *args, **kwargs):
        if self.school_id and self.route.school_id != self.school_id:
            raise ValueError("The route must belong to the same school.")
        super().save(*args, **kwargs)


class BoardingMark(TenantModel):
    """Append-only. The latest row for a trip and student is current."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="marks")
    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="+")
    boarded = models.BooleanField()
    marked_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Boarding marks are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Boarding marks cannot be deleted.")


class SosAlert(TenantModel):
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    trip = models.ForeignKey(Trip, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]

class LocationPing(TenantModel):
    """Append-only GPS point of a running trip."""

    trip = models.ForeignKey(Trip, on_delete=models.PROTECT, related_name="pings")
    latitude = models.FloatField()
    longitude = models.FloatField()
    recorded_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-recorded_at", "-id"]
        indexes = [models.Index(fields=["trip", "recorded_at"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Location pings are immutable.")
        if self.school_id and self.trip.school_id != self.school_id:
            raise ValueError("The trip must belong to the same school.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Location pings cannot be deleted.")


class ReminderLog(TenantModel):
    route = models.ForeignKey(Route, on_delete=models.CASCADE, related_name="+")
    date = models.DateField()
    level = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["route", "date", "level"], name="uniq_reminder_per_route_day_level"),
        ]