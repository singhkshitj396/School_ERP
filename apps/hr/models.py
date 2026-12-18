import os
import uuid

from apps.core.storage import private_storage
import calendar
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from apps.core.models import TenantModel, TimeStampedModel

ZERO = Decimal("0.00")


def money_field(**kwargs):
    return models.DecimalField(
        max_digits=10, decimal_places=2, default=ZERO,
        validators=[MinValueValidator(ZERO)], **kwargs
    )


class Holiday(TenantModel):
    date = models.DateField()
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(fields=["school", "date"], name="uniq_holiday_per_day"),
        ]

    def __str__(self):
        return f"{self.date} {self.name}"

def staff_photo_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"staff_photos/{instance.school_id}/{uuid.uuid4().hex}{ext}"


def staff_document_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"staff_documents/{instance.school_id}/{uuid.uuid4().hex}{ext}"

class StaffProfile(TenantModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_profile"
    )
    employee_code = models.CharField(max_length=30)
    designation = models.CharField(max_length=100, blank=True)
    department = models.CharField(max_length=100, blank=True)
    joining_date = models.DateField()
    basic_salary = money_field()
    allowances = money_field()
    deductions = money_field()
    hra = money_field()
    da = money_field()
    ta = money_field()
    tds = money_field()
    professional_tax = money_field()
    pf_applicable = models.BooleanField(default=False, help_text="Deduct the employee provident fund share.")
    esi_applicable = models.BooleanField(
        default=False, help_text="Deduct ESI when the month's gross is within the ESI limit.")
    track_attendance = models.BooleanField(
        default=True,
        help_text="If off, every working day counts as present unless on unpaid leave.",
    )
    is_active = models.BooleanField(default=True)
    class EmploymentStatus(models.TextChoices):
        ACTIVE = "active", "Employed"
        RESIGNED = "resigned", "Resigned"
        TERMINATED = "terminated", "Terminated"
        RETIRED = "retired", "Retired"
        CONTRACT_ENDED = "contract_ended", "Contract ended"

    photo = models.ImageField(
        upload_to=staff_photo_path, storage=private_storage, blank=True
    )
    employment_status = models.CharField(
        max_length=15, choices=EmploymentStatus.choices,
        default=EmploymentStatus.ACTIVE, db_index=True,
    )
    left_on = models.DateField(null=True, blank=True, help_text="Last working day.")
    left_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee_code"]
        constraints = [
            models.UniqueConstraint(fields=["school", "employee_code"], name="uniq_employee_code"),
        ]

    def __str__(self):
        return f"{self.employee_code} {self.user.get_username()}"

    def save(self, *args, **kwargs):
        if self.school_id and self.user.school_id != self.school_id:
            raise ValueError("The user must belong to the same school.")
        super().save(*args, **kwargs)


class LeaveType(TenantModel):
    name = models.CharField(max_length=60)
    days_per_year = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(366)], help_text="0 means unlimited."
    )
    is_paid = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_leavetype_name"),
        ]

    def __str__(self):
        return self.name


class LeaveRequest(TenantModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_requests")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="requests")
    start_date = models.DateField()
    end_date = models.DateField()
    # days = models.PositiveSmallIntegerField()
    days = models.DecimalField(max_digits=5, decimal_places=1)
    is_half_day = models.BooleanField(default=False)
    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        indexes = [models.Index(fields=["school", "status", "start_date"])]

    def save(self, *args, **kwargs):
        if self.school_id:
            if self.user.school_id != self.school_id or self.leave_type.school_id != self.school_id:
                raise ValueError("User and leave type must belong to the same school.")
        if self.end_date < self.start_date:
            raise ValueError("The end date cannot be before the start date.")
        super().save(*args, **kwargs)


class Payslip(TenantModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        FINAL = "final", "Finalized"
        PAID = "paid", "Paid"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payslips")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    working_days = models.PositiveSmallIntegerField()
    paid_days = models.DecimalField(max_digits=6, decimal_places=2)
    lop_days = models.DecimalField(max_digits=6, decimal_places=2)
    incomplete_days = models.PositiveSmallIntegerField(default=0)
    basic = models.DecimalField(max_digits=10, decimal_places=2)
    allowances = models.DecimalField(max_digits=10, decimal_places=2)
    deductions = models.DecimalField(max_digits=10, decimal_places=2)
    hra = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    da = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    ta = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    tds = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    professional_tax = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    pf_employee = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    esi_employee = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    employer_pf = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    employer_esi = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    lop_deduction = models.DecimalField(max_digits=10, decimal_places=2)
    net_pay = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    paid_on = models.DateField(null=True, blank=True)
    payment_ref = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-year", "-month", "user_id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "user", "year", "month"], name="uniq_payslip_per_month"),
        ]

    @property
    def period_label(self):
        return f"{calendar.month_name[self.month]} {self.year}"

    # @property
    # def gross(self):
    #     return self.basic + self.allowances
    @property
    def gross(self):
        return self.basic + self.hra + self.da + self.ta + self.allowances

    def save(self, *args, **kwargs):
        if self.school_id and self.user.school_id != self.school_id:
            raise ValueError("The user must belong to the same school.")
        if not self._state.adding:
            prior = type(self).all_objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if prior == self.Status.PAID:
                raise ValueError("A paid payslip cannot be changed.")
            if prior == self.Status.FINAL:
                fields = kwargs.get("update_fields")
                allowed = {"status", "paid_on", "payment_ref", "updated_at"}
                if fields is None or not set(fields) <= allowed or self.status != self.Status.PAID:
                    raise ValueError("A finalized payslip can only be marked as paid.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValueError("Only draft payslips can be deleted.")
        return super().delete(*args, **kwargs)

class StaffPersonal(TenantModel):
    class Gender(models.TextChoices):
        MALE = "M", "Male"
        FEMALE = "F", "Female"
        OTHER = "O", "Other"

    profile = models.OneToOneField(StaffProfile, on_delete=models.CASCADE, related_name="personal")
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, choices=Gender.choices, blank=True)
    personal_phone = models.CharField(max_length=15, blank=True)
    personal_email = models.EmailField(blank=True)
    current_address = models.TextField(blank=True)
    permanent_address = models.TextField(blank=True)
    emergency_name = models.CharField(max_length=100, blank=True)
    emergency_phone = models.CharField(max_length=15, blank=True)
    bank_holder_name = models.CharField(max_length=100, blank=True)
    bank_name = models.CharField(max_length=100, blank=True)
    bank_ifsc = models.CharField(max_length=11, blank=True)
    bank_account_enc = models.TextField(blank=True)
    bank_account_last4 = models.CharField(max_length=4, blank=True)
    aadhaar_enc = models.TextField(blank=True)
    aadhaar_last4 = models.CharField(max_length=4, blank=True)
    pan_enc = models.TextField(blank=True)
    pan_last4 = models.CharField(max_length=4, blank=True)

    def save(self, *args, **kwargs):
        if self.school_id and self.profile.school_id != self.school_id:
            raise ValueError("The profile must belong to the same school.")
        super().save(*args, **kwargs)


class StaffQualification(TenantModel):
    class Kind(models.TextChoices):
        EDUCATION = "education", "Education"
        CERTIFICATION = "certification", "Certification"
        EXPERIENCE = "experience", "Previous experience"

    profile = models.ForeignKey(StaffProfile, on_delete=models.CASCADE, related_name="qualifications")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    title = models.CharField(max_length=150)
    institution = models.CharField(max_length=150, blank=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    details = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["kind", "-year", "id"]

    def save(self, *args, **kwargs):
        if self.school_id and self.profile.school_id != self.school_id:
            raise ValueError("The profile must belong to the same school.")
        super().save(*args, **kwargs)


class StaffFamilyMember(TenantModel):
    profile = models.ForeignKey(StaffProfile, on_delete=models.CASCADE, related_name="family_members")
    name = models.CharField(max_length=100)
    relation = models.CharField(max_length=30)
    phone = models.CharField(max_length=15, blank=True)
    occupation = models.CharField(max_length=100, blank=True)
    is_dependent = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]

    def save(self, *args, **kwargs):
        if self.school_id and self.profile.school_id != self.school_id:
            raise ValueError("The profile must belong to the same school.")
        super().save(*args, **kwargs)


class StaffDocument(TenantModel):
    class DocType(models.TextChoices):
        AADHAAR = "aadhaar", "Aadhaar"
        PAN = "pan", "PAN card"
        BANK = "bank", "Bank proof"
        EDUCATION = "education", "Education certificate"
        CERTIFICATION = "certification", "Certification"
        EXPERIENCE = "experience", "Experience letter"
        CONTRACT = "contract", "Appointment / contract"
        OTHER = "other", "Other"

    profile = models.ForeignKey(StaffProfile, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=15, choices=DocType.choices)
    title = models.CharField(max_length=150)
    file = models.FileField(upload_to=staff_document_path, storage=private_storage)
    original_name = models.CharField(max_length=150, blank=True)
    content_type = models.CharField(max_length=50)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if self.school_id and self.profile.school_id != self.school_id:
            raise ValueError("The profile must belong to the same school.")
        super().save(*args, **kwargs)

def percent_field(default):
    return models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal(default),
        validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal("100"))])


class PayrollSettings(TimeStampedModel):
    school = models.OneToOneField("tenants.School", on_delete=models.CASCADE, related_name="payroll_settings")
    weekly_off_days = models.CharField(
        max_length=20, blank=True, default="6",
        help_text="Comma separated weekday numbers: Monday 0 ... Sunday 6.")
    pf_rate = percent_field("12.00")
    employer_pf_rate = percent_field("12.00")
    pf_use_ceiling = models.BooleanField(default=True)
    pf_wage_ceiling = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("25000.00"), validators=[MinValueValidator(ZERO)])
    esi_rate = percent_field("0.75")
    employer_esi_rate = percent_field("3.25")
    esi_wage_ceiling = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("21000.00"), validators=[MinValueValidator(ZERO)])

    class Meta:
        verbose_name_plural = "payroll settings"

    def __str__(self):
        return f"Payroll settings for {self.school}"


class SalaryRevision(TenantModel):
    """A change of pay structure that applies from `effective_from`."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="salary_revisions")
    effective_from = models.DateField()
    basic_salary = money_field()
    hra = money_field()
    da = money_field()
    ta = money_field()
    allowances = money_field()
    deductions = money_field()
    tds = money_field()
    professional_tax = money_field()
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["effective_from", "id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "user", "effective_from"], name="uniq_salary_revision_day"),
        ]

    def save(self, *args, **kwargs):
        if self.school_id and self.user.school_id != self.school_id:
            raise ValueError("The user must belong to the same school.")
        super().save(*args, **kwargs)