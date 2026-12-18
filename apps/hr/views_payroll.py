from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from . import services
from .forms import PayrollSettingsForm, SalaryRevisionForm
from .models import SalaryRevision, StaffProfile


def _salary_access(user):
    if not (user.has_erp_perm("hr.manage") or user.has_erp_perm("hr.payroll")):
        raise PermissionDenied


@erp_permission_required("hr.payroll")
def payroll_settings(request):
    school = require_school(request)
    if school is None:
        return redirect("hr:payroll")
    form = PayrollSettingsForm(request.POST or None, instance=services.get_payroll_settings(school))
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("PAYROLL_SETTINGS_CHANGED", request=request, school=school,
                  message="Payroll settings changed")
        messages.success(request, "Settings saved. Refresh the draft payslips to apply them.")
        return redirect("hr:payroll")
    return render(request, "form_page.html", {
        "form": form, "title": "Payroll settings (weekly offs, PF, ESI)", "cancel_url": "hr:payroll"})


@erp_permission_required("hr.view")
def salary_changes(request, user_pk):
    _salary_access(request.user)
    school = require_school(request)
    if school is None:
        return redirect("hr:staff_list")
    user = get_object_or_404(attendance_services.staff_queryset(school), pk=user_pk)
    profile = StaffProfile.all_objects.filter(user=user).first()
    if profile is None:
        messages.error(request, "Create the staff profile first.")
        return redirect("hr:staff_list")
    today = attendance_services.local_today(school)
    form = SalaryRevisionForm(request.POST or None, user=user, school=school,
                              initial=services.salary_structure_on(user, today) or {})
    if request.method == "POST" and form.is_valid():
        rev = form.save(commit=False)
        rev.school, rev.user, rev.created_by = school, user, request.user
        rev.save()
        audit_log("SALARY_CHANGED", request=request, school=school, object_type="User",
                  object_id=user.pk, message=f"Salary change from {rev.effective_from} for {user.username}")
        messages.success(request, "Salary change saved. Refresh the draft payslips to apply it.")
        return redirect("hr:salary_changes", user_pk=user.pk)
    return render(request, "hr/salary_changes.html", {
        "person": user, "profile": profile, "form": form,
        "revisions": SalaryRevision.all_objects.filter(user=user).order_by("effective_from", "id")})


@erp_permission_required("hr.view")
@require_POST
def salary_delete(request, pk):
    _salary_access(request.user)
    rev = get_object_or_404(SalaryRevision.objects.select_related("user", "school"), pk=pk)
    user, school, day = rev.user, rev.school, rev.effective_from
    rev.delete()
    audit_log("SALARY_CHANGE_DELETED", request=request, school=school, object_type="User",
              object_id=user.pk, message=f"Salary change from {day} for {user.username} deleted")
    messages.success(request, "Salary change removed. Finalized payslips are not affected.")
    return redirect("hr:salary_changes", user_pk=user.pk)