from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TenantModel


class GradeBand(TenantModel):
    """Percentage at or above min_percent earns this grade (highest matching band wins)."""

    grade = models.CharField(max_length=10)
    min_percent = models.DecimalField(
        max_digits=5, decimal_places=2,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    remark = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ["-min_percent"]
        constraints = [
            models.UniqueConstraint(fields=["school", "grade"], name="uniq_grade_per_school"),
            models.UniqueConstraint(fields=["school", "min_percent"], name="uniq_band_min_per_school"),
        ]

    def __str__(self):
        return f"{self.grade} (>= {self.min_percent}%)"


class Exam(TenantModel):
    name = models.CharField(max_length=100)
    session = models.ForeignKey(
        "tenants.AcademicSession", on_delete=models.PROTECT, related_name="+"
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=False)

    class Meta:
        ordering = ["-session__start_date", "name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "session", "name"], name="uniq_exam_name_per_session"),
        ]

    def __str__(self):
        return f"{self.name} ({self.session.name})"

    def save(self, *args, **kwargs):
        if self.school_id and self.session.school_id != self.school_id:
            raise ValueError("The session must belong to the same school.")
        super().save(*args, **kwargs)


class ExamSubject(TenantModel):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="exam_subjects")
    school_class = models.ForeignKey(
        "academics.SchoolClass", on_delete=models.PROTECT, related_name="+"
    )
    subject = models.ForeignKey("academics.Subject", on_delete=models.PROTECT, related_name="+")
    max_marks = models.DecimalField(
        max_digits=6, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    pass_marks = models.DecimalField(
        max_digits=6, decimal_places=2, validators=[MinValueValidator(Decimal("0"))]
    )

    class Meta:
        ordering = ["school_class__display_order", "subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["exam", "school_class", "subject"], name="uniq_exam_class_subject"
            ),
        ]

    def __str__(self):
        return f"{self.exam.name} / {self.school_class.name} / {self.subject.name}"

    def save(self, *args, **kwargs):
        if self.school_id:
            if (self.exam.school_id != self.school_id
                    or self.school_class.school_id != self.school_id
                    or self.subject.school_id != self.school_id):
                raise ValueError("Exam, class and subject must belong to the same school.")
        if self.pass_marks > self.max_marks:
            raise ValueError("Pass marks cannot exceed maximum marks.")
        super().save(*args, **kwargs)


class MarkEntry(TenantModel):
    exam_subject = models.ForeignKey(ExamSubject, on_delete=models.CASCADE, related_name="marks")
    student = models.ForeignKey(
        "students.Student", on_delete=models.PROTECT, related_name="exam_marks"
    )
    marks = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    is_absent = models.BooleanField(default=False)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["exam_subject", "student"], name="uniq_mark_per_student_subject"),
        ]

    def __str__(self):
        return f"{self.student_id} / {self.exam_subject_id}"

    def save(self, *args, **kwargs):
        if self.school_id:
            if (self.exam_subject.school_id != self.school_id
                    or self.student.school_id != self.school_id):
                raise ValueError("Exam subject and student must belong to the same school.")
        if self.is_absent and self.marks is not None:
            raise ValueError("An absent student cannot have marks.")
        if self.marks is not None and (self.marks < 0 or self.marks > self.exam_subject.max_marks):
            raise ValueError("Marks must be between 0 and the maximum marks.")
        super().save(*args, **kwargs)