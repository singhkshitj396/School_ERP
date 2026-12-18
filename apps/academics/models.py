from django.conf import settings
from django.db import models

from apps.core.models import TenantModel

WEEKDAYS = [
    (0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"),
    (4, "Friday"), (5, "Saturday"), (6, "Sunday"),
]
GRID_DAYS = [(0, "Mon"), (1, "Tue"), (2, "Wed"), (3, "Thu"), (4, "Fri"), (5, "Sat")]


class SchoolClass(TenantModel):
    name = models.CharField(max_length=50)
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "name"]
        verbose_name_plural = "classes"
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_class_name_per_school"),
        ]

    def __str__(self):
        return self.name


class Section(TenantModel):
    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE, related_name="sections"
    )
    name = models.CharField(max_length=20)

    class Meta:
        ordering = ["school_class__display_order", "school_class__name", "name"]
        constraints = [
            models.UniqueConstraint(fields=["school_class", "name"], name="uniq_section_name_per_class"),
        ]

    def __str__(self):
        return f"{self.school_class.name}-{self.name}"

    def save(self, *args, **kwargs):
        if self.school_id and self.school_class_id:
            if self.school_class.school_id != self.school_id:
                raise ValueError("Section and class must belong to the same school.")
        super().save(*args, **kwargs)


class Subject(TenantModel):
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "code"], name="uniq_subject_code_per_school"),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class SubjectAssignment(TenantModel):
    """A subject taught in one section, optionally with its teacher."""

    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="assignments")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="assignments")
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["subject__name"]
        constraints = [
            models.UniqueConstraint(fields=["section", "subject"], name="uniq_subject_per_section"),
        ]

    def __str__(self):
        return f"{self.section} / {self.subject.name}"

    def save(self, *args, **kwargs):
        if self.school_id:
            if self.section.school_id != self.school_id or self.subject.school_id != self.school_id:
                raise ValueError("Section and subject must belong to the same school.")
            if self.teacher_id and self.teacher.school_id != self.school_id:
                raise ValueError("The teacher must belong to the same school.")
        super().save(*args, **kwargs)


class Period(TenantModel):
    """One slot of the school's bell schedule."""

    name = models.CharField(max_length=50)
    order = models.PositiveSmallIntegerField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_break = models.BooleanField(default=False)

    class Meta:
        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(fields=["school", "order"], name="uniq_period_order_per_school"),
        ]

    def __str__(self):
        return self.name


class TimetableEntry(TenantModel):
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="timetable_entries")
    day = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    period = models.ForeignKey(Period, on_delete=models.CASCADE, related_name="entries")
    assignment = models.ForeignKey(SubjectAssignment, on_delete=models.CASCADE, related_name="entries")

    class Meta:
        ordering = ["day", "period__order"]
        verbose_name_plural = "timetable entries"
        constraints = [
            models.UniqueConstraint(fields=["section", "day", "period"], name="uniq_timetable_slot"),
        ]

    def __str__(self):
        return f"{self.section} {self.get_day_display()} {self.period}"

    def save(self, *args, **kwargs):
        if self.school_id:
            if (self.section.school_id != self.school_id
                    or self.period.school_id != self.school_id
                    or self.assignment.school_id != self.school_id):
                raise ValueError("Section, period and assignment must belong to the same school.")
        if self.assignment.section_id != self.section_id:
            raise ValueError("The assignment belongs to a different section.")
        super().save(*args, **kwargs)