import zoneinfo
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.students.models import Enrollment

from .models import (
    ZERO, Concession, FeeSettings, FeeStructure, Invoice, InvoiceLine, Payment, Sequence,
)

CENT = Decimal("0.01")
Status = Invoice.Status


class FeeError(Exception):
    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def local_today(school):
    return timezone.now().astimezone(zoneinfo.ZoneInfo(school.timezone)).date()


def get_settings(school):
    obj, _ = FeeSettings.objects.get_or_create(school=school)
    return obj


def next_number(school, key):
    """Atomic per-school counter. Safe to call inside or outside a transaction."""
    with transaction.atomic():
        counter, _ = Sequence.all_objects.get_or_create(school=school, key=key)
        Sequence.all_objects.filter(pk=counter.pk).update(value=F("value") + 1)
        counter.refresh_from_db()
        return counter.value


def with_paid(qs):
    """Annotates invoices with paid_sum (valid payments only)."""
    return qs.annotate(
        paid_sum=Coalesce(
            Sum("payments__amount", filter=Q(payments__voided_at__isnull=True)),
            Value(ZERO),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    )


def paid_total(invoice):
    total = Payment.all_objects.filter(
        invoice=invoice, voided_at__isnull=True
    ).aggregate(s=Sum("amount"))["s"]
    return total or ZERO


def balance(invoice):
    return invoice.total_amount - paid_total(invoice)


def refresh_status(invoice):
    if invoice.status == Status.CANCELLED:
        return
    paid = paid_total(invoice)
    if paid >= invoice.total_amount:
        invoice.status = Status.PAID
    elif paid > 0:
        invoice.status = Status.PARTIAL
    else:
        invoice.status = Status.UNPAID
    invoice.save(update_fields=["status", "updated_at"])


def compute_discount(amount, concession):
    if concession is None:
        return ZERO
    if concession.kind == Concession.Kind.PERCENT:
        discount = (amount * concession.value / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        discount = concession.value
    return min(discount, amount)


# ------------------------------------------------------------- generation ---
@transaction.atomic
def generate_invoices(*, school, session, school_class, fee_heads, title, due_date, issue_date=None):
    """Returns (created, skipped). Students who already have a non-cancelled invoice
    with the same title in the session are skipped."""
    title = (title or "").strip()
    if not title:
        raise FeeError("A title is required.")
    heads = list(fee_heads)
    if not heads:
        raise FeeError("Select at least one fee head.")
    if session.school_id != school.pk or school_class.school_id != school.pk:
        raise FeeError("Session and class must belong to this school.")
    issue_date = issue_date or local_today(school)
    if due_date < issue_date:
        raise FeeError("The due date cannot be before the issue date.")

    structures = {
        s.fee_head_id: s
        for s in FeeStructure.all_objects.filter(
            school=school, session=session, school_class=school_class, fee_head__in=heads
        )
    }
    missing = [h.name for h in heads if h.pk not in structures]
    if missing:
        raise FeeError("No amount is set for this class and session: " + ", ".join(missing))

    enrollments = list(
        Enrollment.all_objects.filter(
            school=school, session=session, school_class=school_class,
            student__status="enrolled",
        ).select_related("student").order_by("student__first_name", "student_id")
    )
    ids = [e.student_id for e in enrollments]
    already = set(
        Invoice.all_objects.filter(
            school=school, session=session, title=title, student_id__in=ids
        ).exclude(status=Status.CANCELLED).values_list("student_id", flat=True)
    )
    concessions = {
        (c.student_id, c.fee_head_id): c
        for c in Concession.all_objects.filter(
            school=school, session=session, student_id__in=ids, fee_head__in=heads
        )
    }

    created = 0
    for e in enrollments:
        if e.student_id in already:
            continue
        lines = []
        total = ZERO
        for head in heads:
            amount = structures[head.pk].amount
            discount = compute_discount(amount, concessions.get((e.student_id, head.pk)))
            lines.append((head, amount, discount))
            total += amount - discount
        invoice = Invoice.all_objects.create(
            school=school, student=e.student, session=session,
            invoice_no=f"INV-{next_number(school, 'invoice'):06d}", title=title,
            issue_date=issue_date, due_date=due_date, total_amount=total,
            status=Status.PAID if total <= 0 else Status.UNPAID,
        )
        InvoiceLine.all_objects.bulk_create([
            InvoiceLine(school=school, invoice=invoice, fee_head=h,
                        description=h.name, amount=a, discount=d)
            for h, a, d in lines
        ])
        created += 1
    return created, len(enrollments) - created


# --------------------------------------------------------------- payments ---
@transaction.atomic
def record_payment(invoice, *, amount, method, reference="", paid_on=None, user=None):
    invoice = Invoice.all_objects.select_for_update().get(pk=invoice.pk)
    school = invoice.school
    if invoice.status == Status.CANCELLED:
        raise FeeError("This invoice is cancelled.")
    if method not in {v for v, _l in Payment.Method.choices}:
        raise FeeError("Invalid payment method.")
    amount = Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise FeeError("The amount must be greater than zero.")
    today = local_today(school)
    paid_on = paid_on or today
    if paid_on > today:
        raise FeeError("The payment date cannot be in the future.")
    due = balance(invoice)
    if due <= 0:
        raise FeeError("This invoice is already fully paid.")
    if amount > due:
        raise FeeError(f"The amount exceeds the balance of {due}.")
    payment = Payment.all_objects.create(
        school=school, invoice=invoice, amount=amount, method=method,
        reference=(reference or "")[:100], paid_on=paid_on,
        receipt_no=f"RCT-{next_number(school, 'receipt'):06d}", received_by=user,
    )
    refresh_status(invoice)
    return payment


@transaction.atomic
def void_payment(payment, *, reason, user):
    payment = Payment.all_objects.select_for_update().get(pk=payment.pk)
    reason = (reason or "").strip()
    if payment.voided_at is not None:
        raise FeeError("This payment is already void.")
    if not reason:
        raise FeeError("A reason is required to void a payment.")
    payment.voided_at = timezone.now()
    payment.void_reason = reason[:255]
    payment.voided_by = user
    payment.save(update_fields=["voided_at", "void_reason", "voided_by", "updated_at"])
    refresh_status(payment.invoice)
    return payment


@transaction.atomic
def cancel_invoice(invoice, *, reason):
    invoice = Invoice.all_objects.select_for_update().get(pk=invoice.pk)
    reason = (reason or "").strip()
    if invoice.status == Status.CANCELLED:
        raise FeeError("This invoice is already cancelled.")
    if paid_total(invoice) > 0:
        raise FeeError("Void the payments of this invoice first.")
    if not reason:
        raise FeeError("A reason is required to cancel an invoice.")
    invoice.status = Status.CANCELLED
    invoice.cancelled_reason = reason[:255]
    invoice.cancelled_at = timezone.now()
    invoice.save(update_fields=["status", "cancelled_reason", "cancelled_at", "updated_at"])
    return invoice


@transaction.atomic
def apply_late_fee(invoice):
    invoice = Invoice.all_objects.select_for_update().get(pk=invoice.pk)
    school = invoice.school
    cfg = get_settings(school)
    if invoice.status == Status.CANCELLED:
        raise FeeError("This invoice is cancelled.")
    if invoice.late_fee_applied:
        raise FeeError("A late fee was already applied to this invoice.")
    if cfg.late_fee_per_day <= 0:
        raise FeeError("No late fee rate is configured in the fee settings.")
    if balance(invoice) <= 0:
        raise FeeError("Nothing is due on this invoice.")
    days_late = (local_today(school) - invoice.due_date).days - cfg.grace_days
    if days_late <= 0:
        raise FeeError("The invoice is not overdue beyond the grace period.")
    fee = (cfg.late_fee_per_day * days_late).quantize(CENT, rounding=ROUND_HALF_UP)
    if cfg.max_late_fee > 0:
        fee = min(fee, cfg.max_late_fee)
    InvoiceLine.all_objects.create(
        school=school, invoice=invoice, fee_head=None,
        description=f"Late fee ({days_late} days)", amount=fee, is_late_fee=True,
    )
    invoice.total_amount = invoice.total_amount + fee
    invoice.late_fee_applied = True
    invoice.save(update_fields=["total_amount", "late_fee_applied", "updated_at"])
    refresh_status(invoice)
    return fee