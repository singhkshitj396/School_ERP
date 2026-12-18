import calendar
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms import HolidayForm, LeaveApplyForm, LeaveTypeForm, MarkPaidForm, StaffProfileForm
from .models import Holiday, LeaveRequest, LeaveType, Payslip, StaffProfile, SalaryRevision

LR = LeaveRequest.Status
PS = Payslip.Status


def _flash(request, exc):
    for error in exc.errors:
        messages.error(request, error)


# ------------------------------------------------------------------ staff ---
@erp_permission_required("hr.view")
def staff_list(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    users = list(attendance_services.staff_queryset(school).select_related("role"))
    profiles = {p.user_id: p for p in StaffProfile.all_objects.filter(school=school)}
    can_manage = request.user.has_erp_perm("hr.manage")
    return render(request, "hr/staff_list.html", {
        "rows": [{"user": u, "profile": profiles.get(u.pk)} for u in users],
        "can_manage": can_manage,
        "show_salary": can_manage or request.user.has_erp_perm("hr.payroll"),
    })


@erp_permission_required("hr.manage")
def profile_edit(request, user_pk):
    school = require_school(request)
    if school is None:
        return redirect("hr:staff_list")
    user = get_object_or_404(attendance_services.staff_queryset(school), pk=user_pk)
    profile = StaffProfile.all_objects.filter(user=user).first()
    form = StaffProfileForm(request.POST or None, instance=profile, school=school)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.user = user
        obj.save()
        audit_log("STAFF_PROFILE_SAVED", request=request, school=school, object_type="User",
                  object_id=user.pk, message=f"Staff profile of {user.username} saved")
        messages.success(request, "Staff profile saved.")
        if SalaryRevision.all_objects.filter(user=user).exists():
            messages.warning(
                request,
                "This person has dated salary changes. Pay edited here only applies "
                "to dates before the first change. Use the Salary page to change pay."
            )
        return redirect("hr:staff_list")
    return render(request, "form_page.html", {
        "form": form, "title": f"Staff profile: {user.get_full_name() or user.username}",
        "cancel_url": "hr:staff_list",
    })


# --------------------------------------------------------------- holidays ---
@erp_permission_required("hr.view")
def holiday_list(request):
    return render(request, "hr/holiday_list.html", {
        "holidays": Holiday.objects.select_related("school").order_by("-date"),
        "can_manage": request.user.has_erp_perm("hr.manage"),
    })


@erp_permission_required("hr.manage")
@require_POST
def holiday_create(request):
    school = require_school(request)
    if school is None:
        return redirect("hr:holidays")
    form = HolidayForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("HOLIDAY_CREATED", request=request, school=school, object_type="Holiday",
                  object_id=obj.pk, message=f"Holiday {obj.date} {obj.name} added")
        messages.success(request, "Holiday added.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:holidays")


@erp_permission_required("hr.manage")
@require_POST
def holiday_delete(request, pk):
    obj = get_object_or_404(Holiday.objects.select_related("school"), pk=pk)
    label, school = f"{obj.date} {obj.name}", obj.school
    obj.delete()
    audit_log("HOLIDAY_DELETED", request=request, school=school, object_type="Holiday",
              object_id=pk, message=f"Holiday {label} removed")
    messages.success(request, "Holiday removed. Draft payslips pick this up when regenerated.")
    return redirect("hr:holidays")


# ------------------------------------------------------------ leave types ---
@erp_permission_required("hr.view")
def leave_type_list(request):
    return render(request, "hr/leave_type_list.html", {
        "types": LeaveType.objects.select_related("school"),
        "can_manage": request.user.has_erp_perm("hr.manage"),
    })


@erp_permission_required("hr.manage")
@require_POST
def leave_type_create(request):
    school = require_school(request)
    if school is None:
        return redirect("hr:leave_types")
    form = LeaveTypeForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("LEAVE_TYPE_CREATED", request=request, school=school, object_type="LeaveType",
                  object_id=obj.pk, message=f"Leave type '{obj.name}' created")
        messages.success(request, "Leave type created.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:leave_types")


@erp_permission_required("hr.manage")
@require_POST
def leave_type_delete(request, pk):
    obj = get_object_or_404(LeaveType.objects.select_related("school"), pk=pk)
    name, school = obj.name, obj.school
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, "This leave type has requests and cannot be deleted.")
    else:
        audit_log("LEAVE_TYPE_DELETED", request=request, school=school, object_type="LeaveType",
                  object_id=pk, message=f"Leave type '{name}' deleted")
        messages.success(request, "Leave type deleted.")
    return redirect("hr:leave_types")


# ------------------------------------------------------------ own leave ---
@erp_permission_required("hr.self")
def my_leave(request):
    user = request.user
    school = user.school
    if school is None:
        messages.error(request, "Only school accounts can use leave.")
        return redirect("dashboard:home")
    today = attendance_services.local_today(school)
    balances = [
        {"type": t, "remaining": services.leave_remaining(user, t, today, [LR.PENDING, LR.APPROVED])}
        for t in LeaveType.all_objects.filter(school=school)
    ]
    return render(request, "hr/my_leave.html", {
        "balances": balances, "form": LeaveApplyForm(school=school),
        "requests": LeaveRequest.all_objects.filter(user=user).select_related("leave_type")[:50],
    })


@erp_permission_required("hr.self")
@require_POST
def leave_apply(request):
    user = request.user
    if user.school is None:
        messages.error(request, "Only school accounts can use leave.")
        return redirect("dashboard:home")
    form = LeaveApplyForm(request.POST, school=user.school)
    if form.is_valid():
        d = form.cleaned_data
        try:
            req = services.apply_leave(
                user=user, leave_type=d["leave_type"], start_date=d["start_date"],
                end_date=d["end_date"], reason=d["reason"],half_day=d.get("half_day", False),
            )
        except services.HRError as exc:
            _flash(request, exc)
        else:
            audit_log("LEAVE_APPLIED", request=request, school=user.school,
                      object_type="LeaveRequest", object_id=req.pk,
                      message=f"{user.username} applied for {req.days:g} day(s) of {req.leave_type.name}")
            messages.success(request, f"Leave request for {req.days:g} day(s) submitted.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:my_leave")


@erp_permission_required("hr.self")
@require_POST
def leave_cancel(request, pk):
    req = get_object_or_404(LeaveRequest.all_objects.filter(user=request.user), pk=pk)
    try:
        services.cancel_leave(req, user=request.user)
    except services.HRError as exc:
        _flash(request, exc)
    else:
        audit_log("LEAVE_CANCELLED", request=request, school=req.school,
                  object_type="LeaveRequest", object_id=req.pk, message="Leave request cancelled")
        messages.success(request, "Request cancelled.")
    return redirect("hr:my_leave")


# --------------------------------------------------------- leave approval ---
@erp_permission_required("hr.approve_leave")
def leave_requests(request):
    status = request.GET.get("status", "pending").strip()
    qs = LeaveRequest.objects.select_related("user", "leave_type")
    if status in LR.values:
        qs = qs.filter(status=status)
    else:
        status = "all"
    page = Paginator(qs.order_by("start_date", "id") if status == "pending" else qs, 50).get_page(
        request.GET.get("page"))
    return render(request, "hr/leave_requests.html", {
        "page": page, "selected_status": status, "status_choices": LR.choices,
    })


@erp_permission_required("hr.approve_leave")
@require_POST
def leave_decide(request, pk):
    req = get_object_or_404(LeaveRequest.objects.select_related("user", "school"), pk=pk)
    action = request.POST.get("action", "")
    if action not in ("approve", "reject"):
        messages.error(request, "Invalid action.")
        return redirect("hr:leave_requests")
    try:
        services.decide_leave(
            req, approve=action == "approve", by=request.user, note=request.POST.get("note", "")
        )
    except services.HRError as exc:
        _flash(request, exc)
    else:
        audit_log("LEAVE_DECIDED", request=request, school=req.school, object_type="LeaveRequest",
                  object_id=req.pk, message=f"Leave of {req.user.username} {action}d")
        messages.success(request, "Request approved." if action == "approve" else "Request rejected.")
    return redirect("hr:leave_requests")


# ---------------------------------------------------------------- payroll ---
def _default_month(school):
    today = attendance_services.local_today(school)
    prev = today.replace(day=1) - timedelta(days=1)
    return prev.year, prev.month


def _month_from(source, school):
    default_year, default_month = _default_month(school)
    try:
        year = int(source.get("year", default_year))
        month = int(source.get("month", default_month))
    except (TypeError, ValueError):
        return default_year, default_month
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        return default_year, default_month
    return year, month


def _payroll_redirect(year, month):
    return redirect(f"{reverse('hr:payroll')}?{urlencode({'year': year, 'month': month})}")


@erp_permission_required("hr.payroll")
def payroll(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    year, month = _month_from(request.GET, school)
    slips = list(
        Payslip.all_objects.filter(school=school, year=year, month=month)
        .select_related("user").order_by("user__first_name", "user__username")
    )
    return render(request, "hr/payroll.html", {
        "year": year, "month": month, "slips": slips,
        "month_choices": [(i, calendar.month_name[i]) for i in range(1, 13)],
        "has_draft": any(s.status == PS.DRAFT for s in slips),
        "net_total": sum((s.net_pay for s in slips), Decimal("0.00")),
        "pay_form": MarkPaidForm(),
    })


@erp_permission_required("hr.payroll")
@require_POST
def payroll_generate(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    year, month = _month_from(request.POST, school)
    try:
        created, updated, skipped = services.generate_payslips(school, year, month)
    except services.HRError as exc:
        _flash(request, exc)
    else:
        audit_log("PAYROLL_GENERATED", request=request, school=school,
                  message=f"Payroll {month:02d}/{year} generated",
                  metadata={"created": created, "updated": updated, "skipped": skipped})
        messages.success(request, f"{created} created, {updated} refreshed, {skipped} skipped (already finalized).")
    return _payroll_redirect(year, month)


@erp_permission_required("hr.payroll")
@require_POST
def payroll_finalize(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    year, month = _month_from(request.POST, school)
    try:
        count = services.finalize_payslips(school, year, month)
    except services.HRError as exc:
        _flash(request, exc)
    else:
        audit_log("PAYROLL_FINALIZED", request=request, school=school,
                  message=f"Payroll {month:02d}/{year} finalized ({count} payslips)")
        messages.success(request, f"{count} payslip(s) finalized.")
    return _payroll_redirect(year, month)


@erp_permission_required("hr.payroll")
def payslip_detail(request, pk):
    slip = get_object_or_404(Payslip.objects.select_related("user", "school"), pk=pk)
    return render(request, "hr/payslip.html", {
        "slip": slip, "profile": StaffProfile.all_objects.filter(user=slip.user).first(),
        "back_url": f"{reverse('hr:payroll')}?{urlencode({'year': slip.year, 'month': slip.month})}",
    })


@erp_permission_required("hr.payroll")
@require_POST
def payslip_pay(request, pk):
    slip = get_object_or_404(Payslip.objects.select_related("user", "school"), pk=pk)
    form = MarkPaidForm(request.POST)
    if form.is_valid():
        try:
            services.mark_paid(slip, paid_on=form.cleaned_data["paid_on"],
                               reference=form.cleaned_data["reference"])
        except services.HRError as exc:
            _flash(request, exc)
        else:
            audit_log("PAYSLIP_PAID", request=request, school=slip.school, object_type="Payslip",
                      object_id=slip.pk, message=f"Payslip {slip.period_label} of {slip.user.username} paid")
            messages.success(request, "Marked as paid.")
    else:
        flash_form_errors(request, form)
    return _payroll_redirect(slip.year, slip.month)


# ----------------------------------------------------------- own payslips ---
def _own_slips(user):
    return Payslip.all_objects.filter(user=user).exclude(status=PS.DRAFT)


@erp_permission_required("hr.self")
def my_payslips(request):
    return render(request, "hr/my_payslips.html", {
        "slips": _own_slips(request.user).order_by("-year", "-month"),
    })


@erp_permission_required("hr.self")
def my_payslip(request, pk):
    slip = get_object_or_404(_own_slips(request.user).select_related("user", "school"), pk=pk)
    return render(request, "hr/payslip.html", {
        "slip": slip, "profile": StaffProfile.all_objects.filter(user=slip.user).first(),
        "back_url": reverse("hr:my_payslips"),
    })