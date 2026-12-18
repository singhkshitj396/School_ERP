import math
from datetime import date, datetime

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.academics.models import Section, SubjectAssignment
from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms import ManualPunchForm, SettingsForm, ZoneForm
from .models import AttendancePunch, CampusZone, StudentAttendanceMark

P = AttendancePunch


def _float(raw, lo, hi):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < lo or value > hi:
        return None
    return value


def _parse_date(raw, default):
    try:
        return date.fromisoformat(raw)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------ staff punch ---
@erp_permission_required("attendance.punch")
def my_punch(request):
    user = request.user
    if user.school_id is None:
        messages.error(request, "Only school accounts can punch attendance.")
        return redirect("dashboard:home")
    school = user.school

    if request.method == "POST":
        punch = services.record_self_punch(
            user,
            lat=_float(request.POST.get("lat"), -90, 90),
            lon=_float(request.POST.get("lon"), -180, 180),
            accuracy=_float(request.POST.get("accuracy"), 0, 1_000_000),
        )
        label = punch.get_punch_type_display()
        if punch.status == P.Status.REJECTED:
            messages.error(request, f"Punch rejected: {punch.flag_reason}")
        elif punch.status == P.Status.FLAGGED:
            messages.warning(request, f"{label} recorded but flagged: {punch.flag_reason}")
        else:
            messages.success(request, f"{label} recorded.")
        return redirect("attendance:my_punch")

    start, end = services.day_bounds(school, services.local_today(school))
    punches = P.all_objects.filter(
        school=school, user=user, punched_at__gte=start, punched_at__lt=end
    ).order_by("punched_at", "id")
    return render(request, "attendance/my_punch.html", {
        "punches": punches, "next_type": services.next_punch_type(school, user),
    })


# ------------------------------------------------------------ staff views ---
@erp_permission_required("attendance.view_staff")
def staff_day(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    day = _parse_date(request.GET.get("date"), services.local_today(school))
    return render(request, "attendance/staff_day.html", {
        "rows": services.staff_day_rows(school, day), "day": day,
        "can_manage": request.user.has_erp_perm("attendance.manage"),
    })


@erp_permission_required("attendance.view_staff")
def punch_log(request):
    qs = AttendancePunch.objects.select_related("user", "student", "recorded_by")
    status = request.GET.get("status", "").strip()
    if status in dict(P.Status.choices):
        qs = qs.filter(status=status)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "attendance/punch_log.html", {
        "page": page, "selected_status": status, "status_choices": P.Status.choices,
    })


@erp_permission_required("attendance.manage")
def manual_punch(request):
    school = require_school(request)
    if school is None:
        return redirect("attendance:staff_day")
    form = ManualPunchForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        punched_at = datetime.combine(d["date"], d["time"], tzinfo=services.school_tz(school))
        try:
            punch = services.record_manual_punch(
                user=d["user"], punch_type=d["punch_type"], punched_at=punched_at,
                reason=d["reason"], recorded_by=request.user,
            )
        except services.AttendanceError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("MANUAL_PUNCH", request=request, school=school,
                      object_type="AttendancePunch", object_id=punch.pk,
                      message=f"Manual {punch.punch_type} for {d['user'].username}: {punch.reason}")
            messages.success(request, "Manual punch recorded.")
            return redirect("attendance:staff_day")
    return render(request, "form_page.html", {
        "form": form, "title": "Manual staff punch", "cancel_url": "attendance:staff_day",
    })


# ------------------------------------------------------- zones & settings ---
@erp_permission_required("attendance.manage")
def zone_list(request):
    school = request.school
    cfg = services.get_settings(school) if school else None
    return render(request, "attendance/zone_list.html", {
        "zones": CampusZone.objects.select_related("school"), "cfg": cfg,
    })


@erp_permission_required("attendance.manage")
def zone_create(request):
    school = require_school(request)
    if school is None:
        return redirect("attendance:zone_list")
    form = ZoneForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        zone = form.save(commit=False)
        zone.school = school
        zone.save()
        audit_log("ZONE_CREATED", request=request, school=school, object_type="CampusZone",
                  object_id=zone.pk, message=f"Campus zone '{zone.name}' created")
        messages.success(request, "Zone created.")
        return redirect("attendance:zone_list")
    return render(request, "form_page.html", {
        "form": form, "title": "New campus zone", "cancel_url": "attendance:zone_list",
    })


@erp_permission_required("attendance.manage")
@require_POST
def zone_delete(request, pk):
    zone = get_object_or_404(CampusZone.objects.select_related("school"), pk=pk)
    name, school = zone.name, zone.school
    zone.delete()
    audit_log("ZONE_DELETED", request=request, school=school, object_type="CampusZone",
              object_id=pk, message=f"Campus zone '{name}' deleted")
    messages.success(request, "Zone deleted.")
    return redirect("attendance:zone_list")


#@erp_permission_required("attendance.manage")
#def settings_edit(request):
#    school = require_school(request)
#    if school is None:
#        return redirect("attendance:zone_list")
#    form = SettingsForm(request.POST or None, instance=services.get_settings(school))
#    if request.method == "POST" and form.is_valid():
#        form.save()
#        audit_log("ATTENDANCE_SETTINGS_CHANGED", request=request, school=school,
#                  message="Attendance settings changed", metadata=form.cleaned_data_for_log()
#                  if hasattr(form, "cleaned_data_for_log") else {})
#        messages.success(request, "Settings saved.")
#        return redirect("attendance:zone_list")
#    return render(request, "form_page.html", {
#        "form": form, "title": "Attendance settings", "cancel_url": "attendance:zone_list",
#    })

@erp_permission_required("attendance.manage")
def settings_edit(request):
    school = require_school(request)
    if school is None:
        return redirect("attendance:zone_list")
    form = SettingsForm(request.POST or None, instance=services.get_settings(school))
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("ATTENDANCE_SETTINGS_CHANGED", request=request, school=school,
                  message="Attendance settings changed")
        messages.success(request, "Settings saved.")
        return redirect("attendance:zone_list")
    return render(request, "form_page.html", {
        "form": form, "title": "Attendance settings", "cancel_url": "attendance:zone_list",
    })

# -------------------------------------------------------- student marking ---
def _sections_for(user, school):
    qs = Section.all_objects.filter(school=school).select_related("school_class")
    if user.has_erp_perm("attendance.manage"):
        return qs
    taught = SubjectAssignment.all_objects.filter(
        school=school, teacher=user
    ).values_list("section_id", flat=True)
    return qs.filter(pk__in=list(taught))


@erp_permission_required("attendance.mark_students")
def student_sections(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    return render(request, "attendance/student_sections.html", {
        "sections": _sections_for(request.user, school),
    })


@erp_permission_required("attendance.mark_students")
def student_mark(request, section_pk):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    section = get_object_or_404(
        _sections_for(request.user, school).select_related("school"), pk=section_pk
    )
    today = services.local_today(school)
    enrollments = services.section_enrollments(section)

    if request.method == "POST":
        day = _parse_date(request.POST.get("date"), None)
        if day is None:
            messages.error(request, "Choose a valid date.")
            return redirect("attendance:student_mark", section_pk=section.pk)
        statuses = {}
        for e in enrollments:
            raw = request.POST.get(f"status_{e.student_id}")
            if raw:
                statuses[e.student_id] = raw
        try:
            changed = services.save_student_marks(section, day, statuses, request.user)
        except services.AttendanceError as exc:
            messages.error(request, str(exc))
        else:
            if changed:
                audit_log("STUDENT_ATTENDANCE_SAVED", request=request, school=school,
                          object_type="Section", object_id=section.pk,
                          message=f"Attendance of {section} for {day} saved ({changed} changes)")
            messages.success(request, f"Attendance saved ({changed} changed).")
        return redirect(f"{request.path}?date={day.isoformat()}")

    day = _parse_date(request.GET.get("date"), today)
    current = services.current_marks(school, [e.student_id for e in enrollments], day)
    rows = [{
        "enrollment": e,
        "current": current[e.student_id].status if e.student_id in current else "",
    } for e in enrollments]
    return render(request, "attendance/student_mark.html", {
        "section": section, "day": day, "today": today, "rows": rows,
        "statuses": StudentAttendanceMark.Status.choices,
    })