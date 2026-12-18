from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TenantModel, TimeStampedModel

ZERO = Decimal("0.00")


class LibrarySettings(TimeStampedModel):
    school = models.OneToOneField(
        "tenants.School", on_delete=models.CASCADE, related_name="library_settings"
    )
    student_loan_days = models.PositiveSmallIntegerField(default=14, validators=[MinValueValidator(1)])
    staff_loan_days = models.PositiveSmallIntegerField(default=30, validators=[MinValueValidator(1)])
    student_max_books = models.PositiveSmallIntegerField(default=2, validators=[MinValueValidator(1)])
    staff_max_books = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1)])
    max_renewals = models.PositiveSmallIntegerField(default=1)
    fine_per_day = models.DecimalField(
        max_digits=8, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)]
    )

    class Meta:
        verbose_name_plural = "library settings"

    def __str__(self):
        return f"Library settings for {self.school}"


class Book(TenantModel):
    title = models.CharField(max_length=200)
    author = models.CharField(max_length=150, blank=True)
    isbn = models.CharField(max_length=20, blank=True)
    category = models.CharField(max_length=100, blank=True)
    publisher = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["title", "id"]

    def __str__(self):
        return self.title


class BookCopy(TenantModel):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        ISSUED = "issued", "Issued"
        LOST = "lost", "Lost"
        WITHDRAWN = "withdrawn", "Withdrawn"

    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name="copies")
    accession_no = models.CharField(max_length=30)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.AVAILABLE, db_index=True
    )

    class Meta:
        ordering = ["accession_no"]
        verbose_name_plural = "book copies"
        constraints = [
            models.UniqueConstraint(fields=["school", "accession_no"], name="uniq_accession_per_school"),
        ]

    def __str__(self):
        return self.accession_no

    def save(self, *args, **kwargs):
        if self.school_id and self.book.school_id != self.school_id:
            raise ValueError("The book must belong to the same school.")
        super().save(*args, **kwargs)


class Loan(TenantModel):
    class Outcome(models.TextChoices):
        RETURNED = "returned", "Returned"
        LOST = "lost", "Lost"

    class FineStatus(models.TextChoices):
        NONE = "none", "No fine"
        DUE = "due", "Fine due"
        PAID = "paid", "Fine paid"
        WAIVED = "waived", "Fine waived"

    copy = models.ForeignKey(BookCopy, on_delete=models.PROTECT, related_name="loans")
    student = models.ForeignKey(
        "students.Student", null=True, blank=True, on_delete=models.PROTECT, related_name="library_loans"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="library_loans",
    )
    issued_on = models.DateField()
    due_date = models.DateField(db_index=True)
    closed_on = models.DateField(null=True, blank=True, db_index=True)
    outcome = models.CharField(max_length=10, choices=Outcome.choices, blank=True)
    renewals = models.PositiveSmallIntegerField(default=0)
    fine_amount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    fine_status = models.CharField(
        max_length=10, choices=FineStatus.choices, default=FineStatus.NONE, db_index=True
    )
    fine_note = models.CharField(max_length=255, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-issued_on", "-id"]
        indexes = [models.Index(fields=["school", "closed_on", "due_date"])]

    @property
    def is_open(self):
        return self.closed_on is None

    def save(self, *args, **kwargs):
        if bool(self.student_id) == bool(self.user_id):
            raise ValueError("A loan has exactly one borrower.")
        if self.school_id:
            person_school = self.student.school_id if self.student_id else self.user.school_id
            if person_school != self.school_id or self.copy.school_id != self.school_id:
                raise ValueError("Copy and borrower must belong to the same school.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Loans cannot be deleted.")