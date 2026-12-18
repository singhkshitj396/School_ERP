from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school
from apps.students.models import Student

from . import services
from .forms import (
    ConcessionForm, FeeHeadForm, FeeStructureForm, GenerateForm, PaymentForm, SettingsForm,
)
from .models import Concession, FeeHead, FeeStructure, Invoice, Payment
from integrations import razorpay_gateway

Status = Invoice.Status


def _flash(request, exc):
    for error in exc.errors:
        messages.error(request, error)


# --------------------------------------------------------------- fee heads ---
@erp_permission_required("fees.view")
def head_list(request):
    return render(request, "fees/fee_head_list.html", {
        "heads": FeeHead.objects.select_related("school"),
    })


@erp_permission_required("fees.manage")
@require_POST
def head_create(request):
    school = require_school(request)
    if school is None:
        return redirect("fees:head_list")
    form = FeeHeadForm(request.POST, school=school)
    if form.is_valid():
        head = form.save(commit=False)
        head.school = school
        head.save()
        audit_log("FEE_HEAD_CREATED", request=request, school=school, object_type="FeeHead",
                  object_id=head.pk, message=f"Fee head '{head.name}' created")
        messages.success(request, "Fee head created.")
    else:
        flash_form_errors(request, form)
    return redirect("fees:head_list")


@erp_permission_required("fees.manage")
@require_POST
def head_delete(request, pk):
    head = get_object_or_404(FeeHead.objects.select_related("school"), pk=pk)
    name, school = head.name, head.school
    try:
        head.delete()
    except ProtectedError:
        messages.error(request, "This fee head is used in a fee structure, concession or invoice.")
    else:
        audit_log("FEE_HEAD_DELETED", request=request, school=school, object_type="FeeHead",
                  object_id=pk, message=f"Fee head '{name}' deleted")
        messages.success(request, "Fee head deleted.")
    return redirect("fees:head_list")


# --------------------------------------------------------------- structure ---
@erp_permission_required("fees.view")
def structure_list(request):
    context = {"structures": FeeStructure.objects.select_related(
        "session", "school_class", "fee_head", "school")}
    if request.school is not None and request.user.has_erp_perm("fees.manage"):
        context["form"] = FeeStructureForm(school=request.school)
    return render(request, "fees/structure_list.html", context)


@erp_permission_required("fees.manage")
@require_POST
def structure_add(request):
    school = require_school(request)
    if school is None:
        return redirect("fees:structure_list")
    form = FeeStructureForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("FEE_STRUCTURE_ADDED", request=request, school=school,
                  object_type="FeeStructure", object_id=obj.pk, message=f"{obj}: {obj.amount}")
        messages.success(request, "Fee amount saved.")
    else:
        flash_form_errors(request, form)
    return redirect("fees:structure_list")


@erp_permission_required("fees.manage")
@require_POST
def structure_delete(request, pk):
    obj = get_object_or_404(
        FeeStructure.objects.select_related("session", "school_class", "fee_head", "school"), pk=pk
    )
    label, school = str(obj), obj.school
    obj.delete()
    audit_log("FEE_STRUCTURE_DELETED", request=request, school=school,
              object_type="FeeStructure", object_id=pk, message=f"{label} removed")
    messages.success(request, "Fee amount removed. Existing invoices are not changed.")
    return redirect("fees:structure_list")


# ------------------------------------------------------------- concessions ---
@erp_permission_required("fees.view")
def concession_list(request):
    context = {"concessions": Concession.objects.select_related(
        "student", "session", "fee_head")}
    if request.school is not None and request.user.has_erp_perm("fees.manage"):
        context["form"] = ConcessionForm(school=request.school)
    return render(request, "fees/concession_list.html", context)


@erp_permission_required("fees.manage")
@require_POST
def concession_add(request):
    school = require_school(request)
    if school is None:
        return redirect("fees:concession_list")
    form = ConcessionForm(request.POST, school=school)
    if form.is_valid():
        d = form.cleaned_data
        obj = Concession.all_objects.create(
            school=school, student=form.student, session=d["session"], fee_head=d["fee_head"],
            kind=d["kind"], value=d["value"], reason=d["reason"],
        )
        audit_log("CONCESSION_ADDED", request=request, school=school, object_type="Concession",
                  object_id=obj.pk,
                  message=f"Concession for {form.student.admission_no}: {obj.kind} {obj.value}")
        messages.success(request, "Concession saved. It applies to invoices generated from now on.")
    else:
        flash_form_errors(request, form)
    return redirect("fees:concession_list")


@erp_permission_required("fees.manage")
@require_POST
def concession_delete(request, pk):
    obj = get_object_or_404(Concession.objects.select_related("student", "school"), pk=pk)
    school, adm = obj.school, obj.student.admission_no
    obj.delete()
    audit_log("CONCESSION_DELETED", request=request, school=school, object_type="Concession",
              object_id=pk, message=f"Concession of {adm} removed")
    messages.success(request, "Concession removed. Existing invoices are not changed.")
    return redirect("fees:concession_list")


# ---------------------------------------------------------------- invoices ---
@erp_permission_required("fees.view")
def invoice_list(request):
    school = request.school
    today = services.local_today(school) if school else timezone.localdate()
    qs = services.with_paid(Invoice.objects.select_related("student", "session"))

    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_no__icontains=q) | Q(invoice_no__icontains=q)
        )
    status = request.GET.get("status", "").strip()
    if status in dict(Status.choices):
        qs = qs.filter(status=status)
    overdue = request.GET.get("overdue") == "1"
    if overdue:
        qs = qs.filter(due_date__lt=today, status__in=[Status.UNPAID, Status.PARTIAL])

    page = Paginator(qs.order_by("-issue_date", "-id"), 25).get_page(request.GET.get("page"))
    page.object_list = list(page.object_list)
    for inv in page.object_list:
        inv.balance = inv.total_amount - inv.paid_sum
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "fees/invoice_list.html", {
        "page": page, "q": q, "selected_status": status, "overdue": overdue,
        "status_choices": Status.choices, "qs_params": urlencode(params),
    })


@erp_permission_required("fees.manage")
def invoice_generate(request):
    school = require_school(request)
    if school is None:
        return redirect("fees:invoice_list")
    form = GenerateForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            created, skipped = services.generate_invoices(
                school=school, session=d["session"], school_class=d["school_class"],
                fee_heads=d["fee_heads"], title=d["title"], due_date=d["due_date"],
            )
        except services.FeeError as exc:
            for error in exc.errors:
                form.add_error(None, error)
        else:
            audit_log("INVOICES_GENERATED", request=request, school=school,
                      message=f"{created} invoices '{d['title']}' for {d['school_class'].name}",
                      metadata={"created": created, "skipped": skipped})
            messages.success(request, f"{created} invoices created, {skipped} skipped (already invoiced).")
            return redirect("fees:invoice_list")
    return render(request, "form_page.html", {
        "form": form, "title": "Generate invoices", "submit_label": "Generate",
        "cancel_url": "fees:invoice_list",
    })


@erp_permission_required("fees.view")
def invoice_detail(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.select_related("student", "session", "school"), pk=pk
    )
    balance = services.balance(invoice)
    can_collect = request.user.has_erp_perm("fees.collect")
    context = {
        "invoice": invoice, "lines": invoice.lines.select_related("fee_head"),
        "payments": invoice.payments.select_related("received_by"),
        "paid": services.paid_total(invoice), "balance": balance,
        "can_collect": can_collect,
        "can_void": request.user.has_erp_perm("fees.void"),
        "open": invoice.status != Status.CANCELLED,
    }
    if can_collect and invoice.status != Status.CANCELLED and balance > 0:
        context["form"] = PaymentForm(initial={
            "amount": balance, "paid_on": services.local_today(invoice.school),
        })
    return render(request, "fees/invoice_detail.html", context)


@erp_permission_required("fees.collect")
@require_POST
def payment_create(request, pk):
    invoice = get_object_or_404(Invoice.objects.select_related("school", "student"), pk=pk)
    form = PaymentForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        try:
            payment = services.record_payment(
                invoice, amount=d["amount"], method=d["method"], reference=d["reference"],
                paid_on=d["paid_on"], user=request.user,
            )
        except services.FeeError as exc:
            _flash(request, exc)
        else:
            audit_log("PAYMENT_RECORDED", request=request, school=invoice.school,
                      object_type="Payment", object_id=payment.pk,
                      message=f"Receipt {payment.receipt_no}: {payment.amount} for {invoice.invoice_no}")
            messages.success(request, "Payment recorded.")
            return redirect("fees:receipt", pk=payment.pk)
    else:
        flash_form_errors(request, form)
    return redirect("fees:invoice_detail", pk=invoice.pk)


@erp_permission_required("fees.void")
@require_POST
def payment_void(request, pk):
    payment = get_object_or_404(Payment.objects.select_related("invoice", "school"), pk=pk)
    try:
        services.void_payment(payment, reason=request.POST.get("reason", ""), user=request.user)
    except services.FeeError as exc:
        _flash(request, exc)
    else:
        audit_log("PAYMENT_VOIDED", request=request, school=payment.school,
                  object_type="Payment", object_id=payment.pk,
                  message=f"Receipt {payment.receipt_no} voided: {payment.void_reason}")
        messages.success(request, "Payment voided.")
    return redirect("fees:invoice_detail", pk=payment.invoice_id)


@erp_permission_required("fees.void")
@require_POST
def invoice_cancel(request, pk):
    invoice = get_object_or_404(Invoice.objects.select_related("school"), pk=pk)
    try:
        services.cancel_invoice(invoice, reason=request.POST.get("reason", ""))
    except services.FeeError as exc:
        _flash(request, exc)
    else:
        audit_log("INVOICE_CANCELLED", request=request, school=invoice.school,
                  object_type="Invoice", object_id=invoice.pk,
                  message=f"Invoice {invoice.invoice_no} cancelled")
        messages.success(request, "Invoice cancelled.")
    return redirect("fees:invoice_detail", pk=invoice.pk)


@erp_permission_required("fees.collect")
@require_POST
def late_fee_apply(request, pk):
    invoice = get_object_or_404(Invoice.objects.select_related("school"), pk=pk)
    try:
        fee = services.apply_late_fee(invoice)
    except services.FeeError as exc:
        _flash(request, exc)
    else:
        audit_log("LATE_FEE_APPLIED", request=request, school=invoice.school,
                  object_type="Invoice", object_id=invoice.pk,
                  message=f"Late fee {fee} added to {invoice.invoice_no}")
        messages.success(request, f"Late fee of {fee} added.")
    return redirect("fees:invoice_detail", pk=invoice.pk)


@erp_permission_required("fees.view")
def receipt(request, pk):
    payment = get_object_or_404(
        Payment.objects.select_related("invoice__student", "invoice__school", "received_by"), pk=pk
    )
    return render(request, "fees/receipt.html", {
        "payment": payment, "invoice": payment.invoice, "student": payment.invoice.student,
#       "back_url": request.build_absolute_uri(
#                redirect("fees:invoice_detail", pk=payment.invoice_id).url),
        "back_url": redirect("fees:invoice_detail", pk=payment.invoice_id).url,
    })


@erp_permission_required("fees.manage")
def settings_edit(request):
    school = require_school(request)
    if school is None:
        return redirect("fees:invoice_list")
    form = SettingsForm(request.POST or None, instance=services.get_settings(school))
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("FEE_SETTINGS_CHANGED", request=request, school=school,
                  message="Fee settings changed")
        messages.success(request, "Settings saved.")
        return redirect("fees:invoice_list")
    return render(request, "form_page.html", {
        "form": form, "title": "Fee settings", "cancel_url": "fees:invoice_list",
    })


# ------------------------------------------------------------ parent portal ---
def _portal_student(request, student_pk):
    qs = Student.objects.filter(guardian_links__guardian__user=request.user).distinct()
    return get_object_or_404(qs, pk=student_pk)


@erp_permission_required("portal.view_children")
def portal_fees(request, student_pk):
    student = _portal_student(request, student_pk)
    invoices = services.with_paid(
        Invoice.objects.filter(student=student).exclude(status=Status.CANCELLED)
    ).order_by("-issue_date", "-id")
    invoices = list(invoices)
    for inv in invoices:
        inv.balance = inv.total_amount - inv.paid_sum
    payments = Payment.objects.filter(
        invoice__student=student, voided_at__isnull=True
    ).select_related("invoice")
    return render(request, "fees/portal_fees.html", {
        "student": student, "invoices": invoices, "payments": payments,
        "online_ready": razorpay_gateway.is_configured(),
    })


@erp_permission_required("portal.view_children")
def portal_receipt(request, student_pk, payment_pk):
    student = _portal_student(request, student_pk)
    payment = get_object_or_404(
        Payment.objects.filter(invoice__student=student, voided_at__isnull=True)
        .select_related("invoice__student", "invoice__school", "received_by"),
        pk=payment_pk,
    )
    return render(request, "fees/receipt.html", {
        "payment": payment, "invoice": payment.invoice, "student": student,
        "back_url": redirect("fees:portal_fees", student_pk=student.pk).url,
    })