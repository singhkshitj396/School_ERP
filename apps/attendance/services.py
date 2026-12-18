import math
import zoneinfo
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.students.models import Enrollment

from .models import (
    AttendancePunch, AttendanceSettings, CampusZone, StudentAttendanceMark,
)

P = AttendancePunch
MAX_SPEED_KMH = 150
MIN_JUMP_M = 500  # ignore GPS jitter below this distance


class AttendanceError(Exception):
    pass


def get_settings(school):
    obj, _ = AttendanceSettings.objects.get_or_create(school=school)
    return obj


def school_tz(school):
    return zoneinfo.ZoneInfo(school.timezone)


def local_today(school):
    return timezone.now().astimezone(school_tz(school)).date()


def day_bounds(school, day):
    start = datetime.combine(day, time.min, tzinfo=school_tz(school))
    return start, start + timedelta(days=1)


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def valid_punches(school):
    return P.all_objects.filter(school=school, status__in=[P.Status.ACCEPTED, P.Status.FLAGGED])


def staff_queryset(school):
    return User.objects.filter(
        school=school, is_active=True, is_superuser=False
    ).exclude(role__code__in=["parent", "student"]).order_by("first_name", "username")


# ---------------------------------------------------------------- punching ---
def next_punch_type(school, user):
    start, end = day_bounds(school, local_today(school))
    last = (
        valid_punches(school)
        .filter(user=user, punched_at__gte=start, punched_at__lt=end)
        .order_by("-punched_at", "-id").first()
    )
    return P.PunchType.OUT if last and last.punch_type == "IN" else P.PunchType.IN


def evaluate_location(cfg, school, lat, lon, accuracy):
    """Returns (status, reason) from the geofence rules only."""
    if cfg.geofence_mode == AttendanceSettings.GeofenceMode.OFF:
        return P.Status.ACCEPTED, ""
    bad = P.Status.REJECTED if cfg.geofence_mode == "reject" else P.Status.FLAGGED
    if lat is None or lon is None:
        return bad, "Location was not provided."
    if accuracy is None or accuracy > cfg.max_accuracy_m:
        return bad, f"GPS accuracy is too low (limit {cfg.max_accuracy_m} m)."
    zones = list(CampusZone.all_objects.filter(school=school, is_active=True))
    if not zones:
        return P.Status.FLAGGED, "No campus zone is configured."
    if any(haversine_m(lat, lon, z.latitude, z.longitude) <= z.radius_m for z in zones):
        return P.Status.ACCEPTED, ""
    return bad, "Outside the campus range."


@transaction.atomic
def record_self_punch(user, *, lat, lon, accuracy, device_ref="", method=P.Method.MOBILE):
    """Staff punch. The server chooses IN/OUT. Always stores a row (even if rejected)."""
    school = user.school
    cfg = get_settings(school)
    now = timezone.now()
    punch_type = next_punch_type(school, user)
    last = valid_punches(school).filter(user=user).order_by("-punched_at", "-id").first()

    if last and (now - last.punched_at).total_seconds() < cfg.duplicate_window_seconds:
        status, reason = P.Status.REJECTED, "Duplicate punch. Please wait before punching again."
    else:
        status, reason = evaluate_location(cfg, school, lat, lon, accuracy)
        if status != P.Status.REJECTED and lat is not None and lon is not None:
            prev = valid_punches(school).filter(
                user=user, latitude__isnull=False, longitude__isnull=False
            ).order_by("-punched_at", "-id").first()
            if prev:
                seconds = (now - prev.punched_at).total_seconds()
                dist = haversine_m(prev.latitude, prev.longitude, lat, lon)
                if seconds > 0 and dist > MIN_JUMP_M and dist / seconds * 3.6 > MAX_SPEED_KMH:
                    status = P.Status.FLAGGED
                    reason = (reason + " " if reason else "") + "Impossible travel speed."

    return P.all_objects.create(
        school=school, user=user, punch_type=punch_type, punched_at=now, method=method,
        device_ref=device_ref[:100], latitude=lat, longitude=lon, accuracy_m=accuracy,
        status=status, flag_reason=reason, recorded_by=user,
    )


@transaction.atomic
def record_manual_punch(*, user, punch_type, punched_at, reason, recorded_by):
    reason = (reason or "").strip()
    if not reason:
        raise AttendanceError("A reason is required for manual punches.")
    if punch_type not in (P.PunchType.IN, P.PunchType.OUT):
        raise AttendanceError("Invalid punch type.")
    if punched_at > timezone.now() + timedelta(minutes=1):
        raise AttendanceError("A manual punch cannot be in the future.")
    if user.school_id is None:
        raise AttendanceError("This account does not belong to a school.")
    return P.all_objects.create(
        school=user.school, user=user, punch_type=punch_type, punched_at=punched_at,
        method=P.Method.MANUAL, status=P.Status.ACCEPTED, reason=reason[:255],
        recorded_by=recorded_by,
    )


# ----------------------------------------------------------------- summary ---
def summarize(punches, cfg, tz):
    """punches: valid (non-rejected) punches of ONE person for ONE day."""
    punches = sorted(punches, key=lambda p: (p.punched_at, p.pk or 0))
    result = {"status": "absent", "late": False, "first_in": None, "last_out": None,
              "hours": None, "flagged": any(p.status == P.Status.FLAGGED for p in punches)}
    if not punches:
        return result
    ins = [p for p in punches if p.punch_type == "IN"]
    if not ins:
        result["status"] = "incomplete"
        return result
    first_in = ins[0].punched_at
    outs = [p.punched_at for p in punches if p.punch_type == "OUT" and p.punched_at > first_in]
    result["first_in"] = first_in.astimezone(tz)
    result["late"] = first_in.astimezone(tz).time() > cfg.late_after
    if not outs:
        result["status"] = "incomplete"
        return result
    last_out = max(outs)
    hours = (last_out - first_in).total_seconds() / 3600
    result["last_out"] = last_out.astimezone(tz)
    result["hours"] = round(hours, 2)
    result["status"] = "half_day" if hours < cfg.half_day_hours else "present"
    return result


def staff_day_rows(school, day):
    cfg = get_settings(school)
    tz = school_tz(school)
    start, end = day_bounds(school, day)
    users = list(staff_queryset(school))
    by_user = {}
    for p in valid_punches(school).filter(
        user__in=users, punched_at__gte=start, punched_at__lt=end
    ):
        by_user.setdefault(p.user_id, []).append(p)
    rows = []
    for u in users:
        row = summarize(by_user.get(u.pk, []), cfg, tz)
        row["user"] = u
        rows.append(row)
    return rows


# ---------------------------------------------------------- student marks ---
def section_enrollments(section):
    session = section.school.current_session
    if session is None:
        return []
    return list(
        Enrollment.all_objects.filter(
            school=section.school, session=session, section=section,
            student__status="enrolled",
        ).select_related("student").order_by("roll_number", "student__first_name", "student_id")
    )


def current_marks(school, student_ids, day):
    marks = StudentAttendanceMark.all_objects.filter(
        school=school, date=day, student_id__in=list(student_ids)
    ).order_by("id")
    return {m.student_id: m for m in marks}  # later rows overwrite earlier ones


@transaction.atomic
def save_student_marks(section, day, statuses, marked_by):
    """statuses: {student_id: status}. Appends a row only when the status changed."""
    school = section.school
    if day > local_today(school):
        raise AttendanceError("Cannot mark attendance for a future date.")
    allowed = {e.student_id for e in section_enrollments(section)}
    valid = {v for v, _l in StudentAttendanceMark.Status.choices}
    for sid, status in statuses.items():
        if sid not in allowed:
            raise AttendanceError("A student is not enrolled in this section.")
        if status not in valid:
            raise AttendanceError("Invalid attendance status.")
    current = current_marks(school, statuses.keys(), day)
    changed = 0
    for sid, status in statuses.items():
        cur = current.get(sid)
        if cur is None or cur.status != status:
            StudentAttendanceMark.all_objects.create(
                school=school, student_id=sid, date=day, status=status, marked_by=marked_by
            )
            changed += 1
    return changed

@transaction.atomic
def record_device_punch(user, *, device_ref, method, score):
    """Punch created by a verified device (e.g. a face kiosk). The server chooses IN/OUT."""
    school = user.school
    cfg = get_settings(school)
    now = timezone.now()
    punch_type = next_punch_type(school, user)
    last = valid_punches(school).filter(user=user).order_by("-punched_at", "-id").first()
    if last and (now - last.punched_at).total_seconds() < cfg.duplicate_window_seconds:
        status, reason = P.Status.REJECTED, "Duplicate punch. Please wait before punching again."
    else:
        status, reason = P.Status.ACCEPTED, ""
    return P.all_objects.create(
        school=school, user=user, punch_type=punch_type, punched_at=now, method=method,
        device_ref=device_ref[:100], status=status, flag_reason=reason,
        verification_score=score,
    )

@transaction.atomic
def record_student_device_punch(student, *, device_ref, method, score):
    """Punch of a student at a verified kiosk. The first accepted IN of the day marks attendance."""
    school = student.school
    cfg = get_settings(school)
    now = timezone.now()
    start, end = day_bounds(school, local_today(school))
    last = (valid_punches(school).filter(student=student, punched_at__gte=start, punched_at__lt=end)
            .order_by("-punched_at", "-id").first())
    punch_type = P.PunchType.OUT if last and last.punch_type == "IN" else P.PunchType.IN
    if last and (now - last.punched_at).total_seconds() < cfg.duplicate_window_seconds:
        status, reason = P.Status.REJECTED, "Duplicate punch. Please wait before punching again."
    else:
        status, reason = P.Status.ACCEPTED, ""
    punch = P.all_objects.create(
        school=school, student=student, punch_type=punch_type, punched_at=now, method=method,
        device_ref=device_ref[:100], status=status, flag_reason=reason, verification_score=score,
    )
    if status == P.Status.ACCEPTED and punch_type == P.PunchType.IN:
        today = local_today(school)
        if not StudentAttendanceMark.all_objects.filter(school=school, student=student, date=today).exists():
            local_time = now.astimezone(school_tz(school)).time()
            mark_status = (StudentAttendanceMark.Status.LATE if local_time > cfg.late_after
                           else StudentAttendanceMark.Status.PRESENT)
            StudentAttendanceMark.all_objects.create(
                school=school, student=student, date=today, status=mark_status, marked_by=None)
    return punch