from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TenantModel, TimeStampedModel

ZERO = Decimal("0.00")


class FeeSettings(TimeStampedModel):
    school = models.OneToOneField(
        "tenants.School", on_delete=models.CASCADE, related_name="fee_settings"
    )
    late_fee_per_day = models.DecimalField(
        max_digits=8, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)]
    )
    grace_days = models.PositiveSmallIntegerField(default=0)
    max_late_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)],
        help_text="0 means no cap.",
    )

    class Meta:
        verbose_name_plural = "fee settings"

    def __str__(self):
        return f"Fee settings for {self.school}"


class Sequence(TenantModel):
    """Per-school counters for invoice and receipt numbers."""

    key = models.CharField(max_length=20)
    value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["school", "key"], name="uniq_sequence_per_school"),
        ]


class FeeHead(TenantModel):
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_feehead_name_per_school"),
        ]

    def __str__(self):
        return self.name


class FeeStructure(TenantModel):
    session = models.ForeignKey("tenants.AcademicSession", on_delete=models.PROTECT, related_name="+")
    school_class = models.ForeignKey("academics.SchoolClass", on_delete=models.PROTECT, related_name="+")
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT, related_name="structures")
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )

    class Meta:
        ordering = ["-session__start_date", "school_class__display_order", "fee_head__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "school_class", "fee_head"], name="uniq_fee_structure"
            ),
        ]

    def __str__(self):
        return f"{self.session.name} / {self.school_class.name} / {self.fee_head.name}"

    def save(self, *args, **kwargs):
        if self.school_id:
            if (self.session.school_id != self.school_id
                    or self.school_class.school_id != self.school_id
                    or self.fee_head.school_id != self.school_id):
                raise ValueError("Session, class and fee head must belong to the same school.")
        super().save(*args, **kwargs)


class Concession(TenantModel):
    class Kind(models.TextChoices):
        PERCENT = "percent", "Percent"
        FIXED = "fixed", "Fixed amount"

    student = models.ForeignKey(
        "students.Student", on_delete=models.CASCADE, related_name="fee_concessions"
    )
    session = models.ForeignKey("tenants.AcademicSession", on_delete=models.PROTECT, related_name="+")
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT, related_name="concessions")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    value = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    reason = models.CharField(max_length=200)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "session", "fee_head"], name="uniq_concession"
            ),
        ]

    def save(self, *args, **kwargs):
        if self.school_id:
            if (self.student.school_id != self.school_id
                    or self.session.school_id != self.school_id
                    or self.fee_head.school_id != self.school_id):
                raise ValueError("Student, session and fee head must belong to the same school.")
        if self.kind == self.Kind.PERCENT and self.value > 100:
            raise ValueError("A percentage concession cannot exceed 100.")
        super().save(*args, **kwargs)


class Invoice(TenantModel):
    class Status(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PARTIAL = "partial", "Partially paid"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"

    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="invoices")
    session = models.ForeignKey("tenants.AcademicSession", on_delete=models.PROTECT, related_name="+")
    invoice_no = models.CharField(max_length=30)
    title = models.CharField(max_length=100)
    issue_date = models.DateField()
    due_date = models.DateField()
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.UNPAID, db_index=True
    )
    late_fee_applied = models.BooleanField(default=False)
    cancelled_reason = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "invoice_no"], name="uniq_invoice_no_per_school"),
        ]
        indexes = [models.Index(fields=["school", "status", "due_date"])]

    def __str__(self):
        return self.invoice_no

    def save(self, *args, **kwargs):
        if self.school_id:
            if self.student.school_id != self.school_id or self.session.school_id != self.school_id:
                raise ValueError("Student and session must belong to the same school.")
        super().save(*args, **kwargs)


class InvoiceLine(TenantModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    fee_head = models.ForeignKey(
        FeeHead, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    description = models.CharField(max_length=150)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    is_late_fee = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]

    @property
    def net(self):
        return self.amount - self.discount


class Payment(TenantModel):
    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        CHEQUE = "cheque", "Cheque"
        UPI = "upi", "UPI"
        BANK = "bank", "Bank transfer"
        CARD = "card", "Card"
        ONLINE = "online", "Online"

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=10, choices=Method.choices)
    reference = models.CharField(max_length=100, blank=True)
    paid_on = models.DateField()
    receipt_no = models.CharField(max_length=30)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=255, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-paid_on", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "receipt_no"], name="uniq_receipt_no_per_school"),
        ]

    @property
    def is_void(self):
        return self.voided_at is not None

    def save(self, *args, **kwargs):
        if not self._state.adding:
            allowed = {"voided_at", "void_reason", "voided_by", "updated_at"}
            fields = kwargs.get("update_fields")
            if fields is None or not set(fields) <= allowed:
                raise ValueError("A payment cannot be edited. Void it instead.")
        elif self.amount is None or self.amount <= 0:
            raise ValueError("A payment amount must be positive.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Payments cannot be deleted. Void them instead.")

class PaymentOrder(TenantModel):
    """One Razorpay order for one invoice. The payment is recorded only after confirmation."""

    class Status(models.TextChoices):
        CREATED = "created", "Awaiting payment"
        PAID = "paid", "Paid"
        NEEDS_REVIEW = "needs_review", "Needs review"
        RESOLVED = "resolved", "Resolved"

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="online_orders")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="INR")
    razorpay_order_id = models.CharField(max_length=60, unique=True)
    razorpay_payment_id = models.CharField(max_length=60, null=True, blank=True, unique=True)
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.CREATED, db_index=True
    )
    payment = models.OneToOneField(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="online_order"
    )
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.razorpay_order_id

    def save(self, *args, **kwargs):
        if self.school_id and self.invoice.school_id != self.school_id:
            raise ValueError("The invoice must belong to the same school.")
        super().save(*args, **kwargs)