import json

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.students.models import Student
from integrations import razorpay_gateway as gw
from integrations.base import NotConfigured

from . import online
from .models import Invoice, PaymentOrder

HANDLED_EVENTS = ("payment.captured", "order.paid")


def _audit(request, order, outcome):
    if order is None:
        return
    if outcome == "paid":
        audit_log("ONLINE_PAYMENT_RECEIVED", request=request, school=order.school,
                  object_type="PaymentOrder", object_id=order.pk,
                  message=f"Online payment {order.razorpay_payment_id} of {order.amount} "
                          f"applied to {order.invoice.invoice_no}")
    elif outcome == "review":
        audit_log("ONLINE_PAYMENT_NEEDS_REVIEW", request=request, school=order.school,
                  object_type="PaymentOrder", object_id=order.pk,
                  message=f"Online payment for {order.invoice.invoice_no} needs review: {order.note}")


def _parent_students(user):
    return Student.objects.filter(guardian_links__guardian__user=user).distinct()


# ------------------------------------------------------------ parent flow ---
@erp_permission_required("portal.view_children")
@require_POST
def portal_pay(request, student_pk, invoice_pk):
    student = get_object_or_404(_parent_students(request.user), pk=student_pk)
    invoice = get_object_or_404(Invoice.objects.filter(student=student), pk=invoice_pk)
    back = redirect("fees:portal_fees", student_pk=student.pk)
    if not gw.is_configured():
        messages.error(request, "Online payment is not available. Please pay at the school office.")
        return back
    try:
        order = online.create_or_reuse_order(invoice, request.user)
    except online.OnlineError as exc:
        messages.error(request, str(exc))
        return back

    key_id, _secret = gw.credentials()
    user = request.user
    prefill = {
        "name": user.get_full_name() or user.get_username(),
        "email": user.email or "", "contact": user.phone or "",
    }
    checkout = {
        "key": key_id, "amount": order.amount_paise, "currency": order.currency,
        "name": invoice.school.display_name,
        "description": f"{invoice.invoice_no} - {invoice.title}",
        "order_id": order.razorpay_order_id,
        "prefill": {k: v for k, v in prefill.items() if v},
    }
    return render(request, "fees/checkout.html", {
        "order": order, "invoice": invoice, "student": student,
        "checkout": checkout, "mode": gw.mode(),
    })


@erp_permission_required("portal.view_children")
@require_POST
def callback(request):
    order_id = request.POST.get("razorpay_order_id", "").strip()
    payment_id = request.POST.get("razorpay_payment_id", "").strip()
    signature = request.POST.get("razorpay_signature", "").strip()
    order = (
        PaymentOrder.all_objects.select_related("invoice").filter(razorpay_order_id=order_id).first()
    )
    if order is None or not _parent_students(request.user).filter(pk=order.invoice.student_id).exists():
        raise Http404
    back = redirect("fees:portal_fees", student_pk=order.invoice.student_id)

    try:
        _key_id, secret = gw.credentials()
    except NotConfigured:
        messages.error(request, "Online payment is not available right now.")
        return back
    if not gw.verify_checkout_signature(order_id, payment_id, signature, secret):
        audit_log("ONLINE_PAYMENT_BAD_SIGNATURE", request=request, school=order.school,
                  object_type="PaymentOrder", object_id=order.pk,
                  message="A payment confirmation with an invalid signature was rejected")
        messages.error(request, "The payment could not be verified. If money was deducted, contact the school.")
        return back
    try:
        entity = gw.fetch_payment(payment_id)
    except gw.GatewayError:
        messages.warning(request, "Your payment is being confirmed. It will appear here shortly.")
        return back

    order, outcome = online.finalize_order(order_id, entity)
    _audit(request, order, outcome)
    if outcome == "paid":
        messages.success(request, f"Payment of {order.amount} received. Receipt {order.payment.receipt_no}.")
    elif outcome == "already":
        messages.info(request, "This payment was already recorded.")
    elif outcome == "pending":
        messages.warning(request, "Your payment is not confirmed yet. It will appear here once the bank confirms it.")
    elif outcome == "review":
        messages.warning(request, "We received your payment but could not apply it automatically. "
                                  "The school office will review it. You will not be charged twice.")
    else:
        messages.error(request, "The payment details did not match. Please contact the school.")
    return back


# ---------------------------------------------------------------- webhook ---
@csrf_exempt
@require_POST
def webhook(request):
    secret = gw.webhook_secret()
    if not secret:
        return HttpResponse("Webhook is not configured.", status=503)
    signature = request.META.get("HTTP_X_RAZORPAY_SIGNATURE", "")
    if not gw.verify_webhook_signature(request.body, signature, secret):
        return HttpResponse("Invalid signature.", status=400)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except ValueError:
        return HttpResponse("Invalid body.", status=400)
    if not isinstance(payload, dict) or payload.get("event") not in HANDLED_EVENTS:
        return HttpResponse("Ignored.")
    try:
        entity = payload["payload"]["payment"]["entity"]
    except (KeyError, TypeError):
        return HttpResponse("Ignored.")
    if not isinstance(entity, dict):
        return HttpResponse("Ignored.")

    order, outcome = online.finalize_order(str(entity.get("order_id") or ""), entity)
    _audit(request, order, outcome)
    return HttpResponse("OK")


# ------------------------------------------------------------ staff screen ---
@erp_permission_required("fees.view")
def online_list(request):
    qs = PaymentOrder.objects.select_related("invoice__student", "school", "payment")
    status = request.GET.get("status", "").strip()
    if status in PaymentOrder.Status.values:
        qs = qs.filter(status=status)
    else:
        status = ""
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "fees/online_list.html", {
        "page": page, "selected_status": status,
        "status_choices": PaymentOrder.Status.choices,
        "review_count": PaymentOrder.objects.filter(status=PaymentOrder.Status.NEEDS_REVIEW).count(),
        "configured": gw.is_configured(), "mode": gw.mode(),
        "webhook_ready": bool(gw.webhook_secret()),
        "webhook_url": request.build_absolute_uri(reverse("fees:online_webhook")),
        "can_resolve": request.user.has_erp_perm("fees.void"),
    })


@erp_permission_required("fees.void")
@require_POST
def online_resolve(request, pk):
    order = get_object_or_404(PaymentOrder.objects.select_related("invoice", "school"), pk=pk)
    note = request.POST.get("note", "").strip()
    if order.status != PaymentOrder.Status.NEEDS_REVIEW:
        messages.error(request, "Only orders that need review can be resolved.")
    elif not note:
        messages.error(request, "Describe how it was resolved (for example: refunded in the Razorpay dashboard).")
    else:
        order.status = PaymentOrder.Status.RESOLVED
        order.note = f"{order.note} | Resolved by {request.user.get_username()}: {note}"[:255]
        order.save(update_fields=["status", "note", "updated_at"])
        audit_log("ONLINE_PAYMENT_RESOLVED", request=request, school=order.school,
                  object_type="PaymentOrder", object_id=order.pk,
                  message=f"Order {order.razorpay_order_id} resolved: {note}")
        messages.success(request, "Marked as resolved.")
    return redirect("fees:online_list")