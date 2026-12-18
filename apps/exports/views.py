from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render

from apps.academics.models import SchoolClass
from apps.accounts.decorators import erp_permission_required
from apps.accounts.models import Role
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core.http import require_school
from apps.exams.models import Exam
from apps.students.models import Student
from apps.tenants.models import AcademicSession

from . import services

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _file_response(content, content_type, filename):
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _deliver(request, school, *, kind, title, headers, rows):
    fmt = request.GET.get("fmt", "csv")
    if fmt not in ("csv", "xlsx"):
        fmt = "csv"
    stamp = attendance_services.local_today(school).strftime("%Y%m%d")
    filename = f"{kind}_{school.code}_{stamp}.{fmt}"
    if fmt == "xlsx":
        try:
            content = services.to_xlsx_bytes(title, headers, rows)
        except ImportError:
            messages.error(request, "Excel export is not installed on this server. Use CSV, or install openpyxl.")
            return None, fmt
        return _file_response(content, XLSX_TYPE, filename), fmt
    return _file_response(services.to_csv_bytes(headers, rows), "text/csv; charset=utf-8", filename), fmt


def _school_id_param(request, name, model, school):
    raw = request.GET.get(name, "").strip()
    if raw.isdigit():
        return model.all_objects.filter(school=school, pk=int(raw)).first()
    return None


def _top_n(request):
    raw = request.GET.get("top", "").strip()
    if raw.isdigit():
        return max(1, min(int(raw), 100))
    return 10


@login_required
def home(request):
    user = request.user
    can_students = user.has_erp_perm("exports.students")
    can_staff = user.has_erp_perm("exports.staff")
    can_results = user.has_erp_perm("exports.results")
    if not (can_students or can_staff or can_results):
        raise PermissionDenied
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    return render(request, "exports/home.html", {
        "can_students": can_students, "can_staff": can_staff, "can_results": can_results,
        "can_fees": user.has_erp_perm("fees.view"),
        "classes": SchoolClass.all_objects.filter(school=school),
        "sessions": AcademicSession.all_objects.filter(school=school).order_by("-start_date"),
        "exams": Exam.all_objects.filter(school=school).select_related("session")
        .order_by("-session__start_date", "name"),
        "student_statuses": Student.Status.choices,
        "fee_filters": services.FEE_FILTERS,
        "staff_statuses": services.STAFF_STATUSES,
        "roles": Role.all_objects.filter(school=school).exclude(code__in=["parent", "student"]),
    })


@erp_permission_required("exports.students")
def students_export(request):
    school = require_school(request)
    if school is None:
        return redirect("exports:home")
    school_class = _school_id_param(request, "cls", SchoolClass, school)
    session = _school_id_param(request, "session", AcademicSession, school) or school.current_session
    status = request.GET.get("status", "").strip()
    if status not in Student.Status.values:
        status = ""
    can_fees = request.user.has_erp_perm("fees.view")
    fee = request.GET.get("fee", "").strip() if can_fees else ""
    if fee not in dict(services.FEE_FILTERS):
        fee = ""

    headers, rows, truncated = services.student_table(
        school, class_id=school_class.pk if school_class else None, status=status,
        fee=fee, include_fees=can_fees, session=session)
    if truncated:
        messages.error(request, f"More than {services.MAX_ROWS} rows. Narrow the filters and try again.")
        return redirect("exports:home")
    response, fmt = _deliver(request, school, kind="students", title="Students",
                             headers=headers, rows=rows)
    if response is None:
        return redirect("exports:home")
    audit_log("EXPORT_STUDENTS", request=request, school=school,
              message=f"{len(rows)} student rows exported ({fmt})",
              metadata={"class_id": school_class.pk if school_class else None, "status": status,
                        "fee": fee, "session_id": session.pk if session else None})
    return response


@erp_permission_required("exports.staff")
def staff_export(request):
    school = require_school(request)
    if school is None:
        return redirect("exports:home")
    status = request.GET.get("status", "active").strip()
    if status not in dict(services.STAFF_STATUSES):
        status = "active"
    role_code = request.GET.get("role", "").strip()[:50]
    headers, rows = services.staff_table(school, status=status, role_code=role_code)
    response, fmt = _deliver(request, school, kind="staff", title="Staff",
                             headers=headers, rows=rows)
    if response is None:
        return redirect("exports:home")
    audit_log("EXPORT_STAFF", request=request, school=school,
              message=f"{len(rows)} staff rows exported ({fmt})",
              metadata={"status": status, "role": role_code})
    return response


@erp_permission_required("exports.results")
def toppers_export(request):
    school = require_school(request)
    if school is None:
        return redirect("exports:home")
    exam = _school_id_param(request, "exam", Exam, school)
    if exam is None:
        messages.error(request, "Choose an exam.")
        return redirect("exports:home")
    school_class = _school_id_param(request, "cls", SchoolClass, school)
    top_n = _top_n(request)
    headers, rows = services.toppers_table(
        school, exam, class_id=school_class.pk if school_class else None, top_n=top_n)
    if not rows:
        messages.error(request, "No students with a final 'pass' result were found for this selection.")
        return redirect("exports:home")
    response, fmt = _deliver(request, school, kind="toppers", title="Toppers",
                             headers=headers, rows=rows)
    if response is None:
        return redirect("exports:home")
    audit_log("EXPORT_TOPPERS", request=request, school=school,
              message=f"{len(rows)} topper rows exported ({fmt})",
              metadata={"exam_id": exam.pk, "class_id": school_class.pk if school_class else None,
                        "top": top_n})
    return response