from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from integrations import razorpay_gateway as gw
from integrations.base import NotConfigured

from . import services
from .models import Invoice, Payment, PaymentOrder

REUSE_MINUTES = 60
MIN_PAISE = 100  # Razorpay minimum is Rs 1


class OnlineError(Exception):
    pass


def to_paise(amount):
    return int((amount * 100).to_integral_value())


def create_or_reuse_order(invoice, user):
    invoice = Invoice.all_objects.select_related("school", "student").get(pk=invoice.pk)
    if invoice.status == Invoice.Status.CANCELLED:
        raise OnlineError("This invoice is cancelled.")
    due = services.balance(invoice)
    if due <= 0:
        raise OnlineError("Nothing is due on this invoice.")
    paise = to_paise(due)
    if paise < MIN_PAISE:
        raise OnlineError("The balance is below the minimum online payment of 1.00.")

    cutoff = timezone.now() - timedelta(minutes=REUSE_MINUTES)
    existing = PaymentOrder.all_objects.filter(
        invoice=invoice, status=PaymentOrder.Status.CREATED,
        amount_paise=paise, created_at__gte=cutoff,
    ).order_by("-id").first()
    if existing is not None:
        return existing

    try:
        data = gw.create_order(
            amount_paise=paise, receipt=invoice.invoice_no,
            notes={"invoice_no": invoice.invoice_no, "school": invoice.school.code},
        )
    except NotConfigured:
        raise OnlineError("Online payment is not available.")
    except gw.GatewayError as exc:
        raise OnlineError(str(exc))
    return PaymentOrder.all_objects.create(
        school=invoice.school, invoice=invoice, amount=due, amount_paise=paise,
        currency="INR", razorpay_order_id=data["id"], created_by=user,
    )


def _flag(order, payment_id, note):
    order.status = PaymentOrder.Status.NEEDS_REVIEW
    order.razorpay_payment_id = payment_id
    order.note = note[:255]
    order.save(update_fields=["status", "razorpay_payment_id", "note", "updated_at"])
    return order


def finalize_order(razorpay_order_id, entity):
    """
    Idempotent. entity is a Razorpay payment object (from the API or a signed webhook).
    Returns (order, outcome); outcome is one of:
    paid, already, pending, review, invalid, unknown.
    """
    with transaction.atomic():
        order = (
            PaymentOrder.all_objects.select_for_update()
            .select_related("invoice", "school")
            .filter(razorpay_order_id=razorpay_order_id).first()
        )
        if order is None:
            return None, "unknown"
        if order.payment_id or order.status != PaymentOrder.Status.CREATED:
            return order, "already"

        payment_id = str(entity.get("id") or "")
        if not payment_id or entity.get("order_id") != order.razorpay_order_id:
            return order, "invalid"
        if entity.get("status") != "captured":
            return order, "pending"
        if entity.get("amount") != order.amount_paise or entity.get("currency") != order.currency:
            return _flag(order, payment_id, "The gateway amount or currency differs from the order."), "review"

        try:
            with transaction.atomic():
                payment = services.record_payment(
                    order.invoice, amount=order.amount, method=Payment.Method.ONLINE,
                    reference=payment_id, user=None,
                )
        except services.FeeError as exc:
            return _flag(order, payment_id, "; ".join(exc.errors)), "review"

        order.payment = payment
        order.razorpay_payment_id = payment_id
        order.status = PaymentOrder.Status.PAID
        order.save(update_fields=["payment", "razorpay_payment_id", "status", "updated_at"])
        return order, "paid"