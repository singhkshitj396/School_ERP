from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TenantModel


class Hostel(TenantModel):
    class Kind(models.TextChoices):
        BOYS = "boys", "Boys"
        GIRLS = "girls", "Girls"
        MIXED = "mixed", "Mixed"

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    warden = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_hostel_name_per_school"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.school_id and self.warden_id and self.warden.school_id != self.school_id:
            raise ValueError("The warden must belong to the same school.")
        super().save(*args, **kwargs)


class Room(TenantModel):
    hostel = models.ForeignKey(Hostel, on_delete=models.PROTECT, related_name="rooms")
    number = models.CharField(max_length=20)
    capacity = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(50)])
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["hostel_id", "number"]
        constraints = [
            models.UniqueConstraint(fields=["hostel", "number"], name="uniq_room_number_per_hostel"),
        ]

    def __str__(self):
        return f"{self.hostel.name} - {self.number}"

    def save(self, *args, **kwargs):
        if self.school_id and self.hostel.school_id != self.school_id:
            raise ValueError("The hostel must belong to the same school.")
        super().save(*args, **kwargs)


class Allocation(TenantModel):
    student = models.ForeignKey(
        "students.Student", on_delete=models.PROTECT, related_name="hostel_allocations"
    )
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="allocations")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, db_index=True)
    vacate_reason = models.CharField(max_length=255, blank=True)
    allocated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-start_date", "-id"]
        indexes = [models.Index(fields=["school", "end_date"])]

    @property
    def is_open(self):
        return self.end_date is None

    def save(self, *args, **kwargs):
        if self.school_id and (self.student.school_id != self.school_id
                               or self.room.school_id != self.school_id):
            raise ValueError("Student and room must belong to the same school.")
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("The end date cannot be before the start date.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Allocations cannot be deleted.")