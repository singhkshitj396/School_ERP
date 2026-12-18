from datetime import date, timedelta

from django.contrib import messages
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core.http import require_school
from apps.students.models import Student

from . import anomalies, services
from .models import FaceTemplate


@erp_permission_required("biometrics.view")
def student_template_list(request):
    rows = (
        FaceTemplate.objects.filter(student__isnull=False)
        .values("student_id", "student__first_name", "student__last_name", "student__admission_no")
        .annotate(count=Count("id"), consent=Max("consent_given_at"), model=Max("model_name"),
                  note=Max("consent_note"))
        .order_by("student__first_name", "student_id")
    )
    return render(request, "biometrics/student_templates.html", {
        "rows": rows, "can_manage": request.user.has_erp_perm("biometrics.manage")})


@erp_permission_required("biometrics.manage")
@require_POST
def student_template_delete(request, student_pk):
    school = require_school(request)
    if school is None:
        return redirect("biometrics:student_template_list")
    student = get_object_or_404(Student.objects.filter(school=school), pk=student_pk)
    count = services.delete_student_templates(student)
    audit_log("FACE_TEMPLATES_DELETED", request=request, school=school, object_type="Student",
              object_id=student.pk, message=f"{count} face template(s) of student {student.admission_no} deleted")
    messages.success(request, "Face data deleted.")
    return redirect("biometrics:student_template_list")


def _date(raw):
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


@erp_permission_required("biometrics.reports")
def anomalies_view(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    end = _date(request.GET.get("end")) or attendance_services.local_today(school)
    start = _date(request.GET.get("start")) or end - timedelta(days=6)
    if start > end:
        start = end
    if (end - start).days > anomalies.MAX_DAYS - 1:
        start = end - timedelta(days=anomalies.MAX_DAYS - 1)
    result = anomalies.find_anomalies(school, start, end)
    kind = request.GET.get("kind", "")
    rows = [r for r in result["rows"] if r["kind"] == kind] if kind in anomalies.LABELS else result["rows"]
    return render(request, "biometrics/anomalies.html", {
        "rows": rows, "start": start, "end": end, "kind": kind if kind in anomalies.LABELS else "",
        "kinds": list(anomalies.LABELS.items()), "truncated": result["truncated"]})