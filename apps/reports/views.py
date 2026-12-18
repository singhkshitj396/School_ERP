import re
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.academics.models import SchoolClass, Section
from apps.accounts.decorators import erp_permission_required
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core.http import require_school
from apps.exports import services as export_services

from . import services

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv; charset=utf-8"
safe_cell = getattr(export_services, "safe_cell", lambda value: value)


def _month(raw, today):
    try:
        year, month = (int(p) for p in (raw or "").split("-"))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    except ValueError:
        pass
    return today.year, today.month


def _date(raw):
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _number(raw, default, low, high):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def _deliver(request, school, report, title, headers, rows, filename):
    rows = [[safe_cell(v) if isinstance(v, str) else v for v in row] for row in rows]
    content, ctype, ext = None, CSV, "csv"
    if request.GET.get("fmt") == "xlsx":
        try:
            content, ctype, ext = export_services.to_xlsx_bytes(title, headers, rows), XLSX, "xlsx"
        except ImportError:
            content = None
    if content is None:
        content = export_services.to_csv_bytes(headers, rows)
    audit_log("REPORT_EXPORTED", request=request, school=school, message=f"{report} report exported ({len(rows)} rows)",
              metadata={"report": report, "format": ext, "rows": len(rows)})
    response = HttpResponse(content, content_type=ctype)
    response["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9_-]+", "-", filename)}.{ext}"'
    response["Cache-Control"] = "no-store"
    return response


@erp_permission_required("reports.attendance")
def attendance_register(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    today = attendance_services.local_today(school)
    year, month = _month(request.GET.get("month"), today)
    start, end = services.month_bounds(year, month)
    threshold = _number(request.GET.get("threshold"), 75, 1, 100)
    sections = Section.objects.select_related("school_class").order_by(
        "school_class__display_order", "school_class__name", "name")
    section, data, raw = None, None, request.GET.get("section", "")
    if raw.isdigit():
        section = get_object_or_404(sections, pk=int(raw))
        data = services.class_register(school, section, start, end, threshold)
        if request.GET.get("fmt") in ("csv", "xlsx"):
            headers = ["Roll", "Student", "Admission no", "Present", "Late", "Absent", "Leave", "Not marked",
                       "Attendance %"]
            rows = [[r["roll"] or "", r["name"], r["adm_no"], r["present"], r["late"], r["absent"], r["leave"],
                     r["not_marked"], "" if r["pct"] is None else r["pct"]] for r in data["rows"]]
            label = f"{section.school_class.name}-{section.name}"
            return _deliver(request, school, "attendance register", f"{label} {year}-{month:02d}", headers, rows,
                            f"attendance_{label}_{year}-{month:02d}")
    query = urlencode({"section": section.pk, "month": f"{year}-{month:02d}", "threshold": threshold}) if section else ""
    return render(request, "reports/register.html", {
        "sections": sections, "section": section, "data": data, "month": f"{year}-{month:02d}",
        "threshold": threshold, "export_query": query})


@erp_permission_required("reports.attendance")
def low_attendance(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    today = attendance_services.local_today(school)
    end = _date(request.GET.get("end")) or today
    start = _date(request.GET.get("start")) or end.replace(day=1)
    if start > end:
        start = end
    if (end - start).days > 365:
        start = end - timedelta(days=365)
    threshold = _number(request.GET.get("threshold"), 75, 1, 100)
    min_days = int(_number(request.GET.get("min_days"), 5, 1, 366))
    class_raw = request.GET.get("cls", "")
    school_class = get_object_or_404(SchoolClass.objects.all(), pk=int(class_raw)) if class_raw.isdigit() else None
    rows = services.low_attendance(school, start, end, threshold, min_days, school_class.pk if school_class else None)
    if request.GET.get("fmt") in ("csv", "xlsx"):
        headers = ["Student", "Admission no", "Class", "Marked days", "Present", "Late", "Absent", "Attendance %",
                   "Guardian", "Guardian phone"]
        data = [[r["name"], r["adm_no"], r["class_label"], r["marked"], r["present"], r["late"], r["absent"],
                 r["pct"], r["guardian_name"], r["guardian_phone"]] for r in rows]
        return _deliver(request, school, "low attendance", "Low attendance", headers, data,
                        f"low-attendance_{start}_{end}")
    query = urlencode({"start": start, "end": end, "threshold": threshold, "min_days": min_days,
                       "cls": school_class.pk if school_class else ""})
    return render(request, "reports/low_attendance.html", {
        "rows": rows, "start": start, "end": end, "threshold": threshold, "min_days": min_days,
        "school_class": school_class, "classes": SchoolClass.objects.all(), "export_query": query})


@erp_permission_required("students.change_status")
def graduate(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    counts = services.class_counts(school)
    classes = [(c, counts.get(c.pk, 0)) for c in SchoolClass.objects.all()]
    raw = request.GET.get("cls", "")
    selected = get_object_or_404(SchoolClass.objects.all(), pk=int(raw)) if raw.isdigit() else None
    preview = None
    if selected is not None:
        try:
            preview = services.preview_graduation(school, selected)
        except services.ReportError as exc:
            messages.error(request, str(exc))
    return render(request, "reports/graduate.html", {
        "classes": classes, "selected": selected, "preview": preview, "session": school.current_session})


@erp_permission_required("students.change_status")
@require_POST
def graduate_run(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    raw = request.POST.get("cls", "")
    school_class = get_object_or_404(SchoolClass.objects.all(), pk=int(raw) if raw.isdigit() else 0)
    back = redirect(f"{request.path.rsplit('run/', 1)[0]}?cls={school_class.pk}")
    if request.POST.get("confirm", "").strip().lower() != school_class.name.strip().lower():
        messages.error(request, f"To confirm, type the class name exactly: {school_class.name}")
        return back
    try:
        result = services.graduate_class(
            school=school, school_class=school_class, reason=request.POST.get("reason", ""),
            cleanup=request.POST.get("cleanup") == "on", user=request.user)
    except services.ReportError as exc:
        messages.error(request, str(exc))
        return back
    audit_log("CLASS_GRADUATED", request=request, school=school, object_type="SchoolClass",
              object_id=school_class.pk, message=f"{result['graduated']} student(s) of {school_class.name} graduated",
              metadata={k: (len(v) if k == "failed" else v) for k, v in result.items()})
    messages.success(request, f"{result['graduated']} student(s) moved to Alumni. "
                              f"Hostel beds vacated: {result['hostel']}, transport removed: {result['transport']}, "
                              f"ID cards revoked: {result['cards']}.")
    for name, problem in result["failed"]:
        messages.error(request, f"{name} was not graduated: {problem}")
    return redirect("reports:graduate")