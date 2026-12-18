from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from decimal import Decimal

from django.core.validators import MinValueValidator

from apps.core.storage import private_storage, random_upload_path
from apps.core.models import TenantModel

phone_validator = RegexValidator(r"^\+?\d{10,15}$", "Enter a valid phone number.")


class Student(TenantModel):
    class Status(models.TextChoices):
        ENROLLED = "enrolled", "Enrolled"
        SUSPENDED = "suspended", "Suspended"
        TRANSFERRED = "transferred", "Transferred out"
        WITHDRAWN = "withdrawn", "Withdrawn"
        ALUMNI = "alumni", "Alumni"

    class Gender(models.TextChoices):
        MALE = "M", "Male"
        FEMALE = "F", "Female"
        OTHER = "O", "Other"

    # Statuses that count against the plan's student limit
    ACTIVE_STATUSES = ("enrolled", "suspended")

    admission_no = models.CharField(max_length=30)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    date_of_birth = models.DateField()
    gender = models.CharField(max_length=1, choices=Gender.choices)
    blood_group = models.CharField(max_length=5, blank=True)
    #photo = models.ImageField(upload_to="student_photos/", blank=True)
    photo = models.ImageField(upload_to=random_upload_path, storage=private_storage, blank=True)    
    address = models.TextField(blank=True)
    admission_date = models.DateField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ENROLLED, db_index=True
    )

    class Meta:
        ordering = ["first_name", "last_name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "admission_no"], name="uniq_admission_no_per_school"),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.admission_no})"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()


class Guardian(TenantModel):
    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=15, validators=[phone_validator])
    email = models.EmailField(blank=True)
    occupation = models.CharField(max_length=100, blank=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="guardian_profile",
    )

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["school", "phone"])]

    def __str__(self):
        return f"{self.name} ({self.phone})"


class StudentGuardian(TenantModel):
    class Relation(models.TextChoices):
        FATHER = "father", "Father"
        MOTHER = "mother", "Mother"
        GUARDIAN = "guardian", "Guardian"
        OTHER = "other", "Other"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="guardian_links")
    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name="student_links")
    relation = models.CharField(max_length=20, choices=Relation.choices)
    is_primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "guardian"], name="uniq_student_guardian"),
        ]

    def __str__(self):
        return f"{self.guardian.name} -> {self.student.full_name}"


class Enrollment(TenantModel):
    """One row per student per academic session (the class history)."""

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    session = models.ForeignKey("tenants.AcademicSession", on_delete=models.PROTECT, related_name="+")
    school_class = models.ForeignKey("academics.SchoolClass", on_delete=models.PROTECT, related_name="+")
    section = models.ForeignKey("academics.Section", on_delete=models.PROTECT, related_name="+")
    roll_number = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "session"], name="uniq_enrollment_per_session"),
        ]

    def __str__(self):
        return f"{self.student.full_name} / {self.session.name}"


class StatusHistory(TenantModel):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    reason = models.CharField(max_length=255)
    effective_date = models.DateField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "status history"


class AdmissionApplication(TenantModel):
    class Status(models.TextChoices):
        NEW = "new", "New"
        REVIEW = "review", "Under review"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        ENROLLED = "enrolled", "Enrolled"

    applicant_first_name = models.CharField(max_length=100)
    applicant_last_name = models.CharField(max_length=100, blank=True)
    date_of_birth = models.DateField()
    gender = models.CharField(max_length=1, choices=Student.Gender.choices)
    class_applied = models.ForeignKey("academics.SchoolClass", on_delete=models.PROTECT, related_name="+")
    guardian_name = models.CharField(max_length=150)
    guardian_relation = models.CharField(
        max_length=20, choices=StudentGuardian.Relation.choices, default="father"
    )
    guardian_phone = models.CharField(max_length=15, validators=[phone_validator])
    guardian_email = models.EmailField(blank=True)
    previous_school = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    student = models.ForeignKey(
        Student, null=True, blank=True, on_delete=models.SET_NULL, related_name="applications"
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.applicant_first_name} {self.applicant_last_name}".strip()

    @property
    def applicant_name(self):
        return str(self)

class StudentPersonal(TenantModel):
    class Category(models.TextChoices):
        GENERAL = "general", "General"
        OBC = "obc", "OBC"
        SC = "sc", "SC"
        ST = "st", "ST"
        EWS = "ews", "EWS"
        OTHER = "other", "Other"

    student = models.OneToOneField(Student, on_delete=models.CASCADE, related_name="personal")
    religion = models.CharField(max_length=50, blank=True)
    category = models.CharField(max_length=10, choices=Category.choices, blank=True)
    nationality = models.CharField(max_length=50, default="Indian")
    previous_school = models.CharField(max_length=200, blank=True)
    medical_notes = models.CharField(max_length=255, blank=True)
    aadhaar_enc = models.TextField(blank=True)
    aadhaar_last4 = models.CharField(max_length=4, blank=True)
    pan_enc = models.TextField(blank=True)
    pan_last4 = models.CharField(max_length=4, blank=True)

    def save(self, *args, **kwargs):
        if self.school_id and self.student.school_id != self.school_id:
            raise ValueError("The student must belong to the same school.")
        super().save(*args, **kwargs)


class GuardianPersonal(TenantModel):
    guardian = models.OneToOneField(Guardian, on_delete=models.CASCADE, related_name="personal")
    education = models.CharField(max_length=100, blank=True)
    annual_income = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    address = models.TextField(blank=True)
    photo = models.ImageField(upload_to=random_upload_path, storage=private_storage, blank=True)
    aadhaar_enc = models.TextField(blank=True)
    aadhaar_last4 = models.CharField(max_length=4, blank=True)
    pan_enc = models.TextField(blank=True)
    pan_last4 = models.CharField(max_length=4, blank=True)

    def save(self, *args, **kwargs):
        if self.school_id and self.guardian.school_id != self.school_id:
            raise ValueError("The guardian must belong to the same school.")
        super().save(*args, **kwargs)


class BaseDocument(TenantModel):
    doc_type = models.CharField(max_length=20)
    title = models.CharField(max_length=150)
    file = models.FileField(upload_to=random_upload_path, storage=private_storage)
    original_name = models.CharField(max_length=150, blank=True)
    content_type = models.CharField(max_length=50)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        abstract = True
        ordering = ["-created_at", "-id"]


class StudentDocument(BaseDocument):
    class DocType(models.TextChoices):
        BIRTH = "birth_certificate", "Birth certificate"
        TRANSFER = "transfer_certificate", "Transfer certificate"
        AADHAAR = "aadhaar", "Aadhaar"
        PAN = "pan", "PAN card"
        MARKSHEET = "marksheet", "Previous marksheet"
        MEDICAL = "medical", "Medical record"
        ADDRESS = "address_proof", "Address proof"
        OTHER = "other", "Other"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="documents")

    def save(self, *args, **kwargs):
        if self.school_id and self.student.school_id != self.school_id:
            raise ValueError("The student must belong to the same school.")
        super().save(*args, **kwargs)


class GuardianDocument(BaseDocument):
    class DocType(models.TextChoices):
        AADHAAR = "aadhaar", "Aadhaar"
        PAN = "pan", "PAN card"
        PHOTO_ID = "photo_id", "Photo ID"
        ADDRESS = "address_proof", "Address proof"
        OTHER = "other", "Other"

    guardian = models.ForeignKey(Guardian, on_delete=models.CASCADE, related_name="documents")

    def save(self, *args, **kwargs):
        if self.school_id and self.guardian.school_id != self.school_id:
            raise ValueError("The guardian must belong to the same school.")
        super().save(*args, **kwargs)