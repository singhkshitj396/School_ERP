from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.conf import settings

from apps.attendance import services as att
from apps.attendance.models import AttendancePunch as P
from apps.attendance.models import StudentAttendanceMark
from apps.audit.models import AuditLog
from apps.hr import services as hr_services

from .models import RegisteredDevice

ODD_BEFORE, ODD_AFTER = time(5, 0), time(21, 0)
RAPID_MINUTES = 10
NO_MATCH_PER_DAY = 5
BORDERLINE_RATIO = 0.85
MAX_DAYS = 31
MAX_ROWS = 500
LABELS = {
    "odd_hours": "Punch at an unusual hour",
    "non_working_day": "Punch on a weekly off or holiday",
    "borderline": "Borderline face match",
    "rapid_cycle": "Entered and left within minutes",
    "no_exit": "No exit punch",
    "conflict": "Kiosk entry but marked absent",
    "unknown_faces": "Many unrecognised faces at a kiosk",
}


def find_anomalies(school, start, end):
    tz = att.school_tz(school)
    lo = att.day_bounds(school, start)[0]
    hi = att.day_bounds(school, end)[1]
    holidays = hr_services.holiday_dates(school, start, end)
    offs = hr_services.weekly_offs(school)
    today = att.local_today(school)
    limit = settings.FACE_MATCH_THRESHOLD * BORDERLINE_RATIO
    punches = list(
        P.all_objects.filter(
            school=school, method__in=[P.Method.FACE, P.Method.FINGERPRINT],
            punched_at__gte=lo, punched_at__lt=hi,
        ).exclude(status=P.Status.REJECTED).select_related("user", "student").order_by("punched_at", "id"))
    rows = []

    def who(p):
        if p.student_id:
            return f"{p.student.full_name} (student)"
        return f"{p.user.get_full_name() or p.user.username} (staff)"

    def add(kind, when, person, detail=""):
        rows.append({"kind": kind, "label": LABELS[kind], "when": when, "who": person, "detail": detail})

    flagged_days = set()
    by_student_day = defaultdict(list)
    for p in punches:
        local = p.punched_at.astimezone(tz)
        day = local.date()
        owner = ("s", p.student_id) if p.student_id else ("u", p.user_id)
        if local.time() < ODD_BEFORE or local.time() >= ODD_AFTER:
            add("odd_hours", p.punched_at, who(p), f"{p.punch_type} at {local:%H:%M}")
        if not hr_services.is_working_day(day, holidays, offs) and (owner, day) not in flagged_days:
            flagged_days.add((owner, day))
            add("non_working_day", p.punched_at, who(p), f"{day:%d %b %Y}")
        if p.verification_score is not None and p.verification_score >= limit:
            add("borderline", p.punched_at, who(p),
                f"score {p.verification_score:.2f} (limit {settings.FACE_MATCH_THRESHOLD})")
        if p.student_id:
            by_student_day[(p.student_id, day)].append(p)

    student_ids = {sid for sid, _day in by_student_day}
    latest_mark = {}
    if student_ids:
        for mark in StudentAttendanceMark.all_objects.filter(
                school=school, student_id__in=student_ids, date__gte=start, date__lte=end).order_by("id"):
            latest_mark[(mark.student_id, mark.date)] = mark.status
    for (sid, day), items in by_student_day.items():
        person = who(items[0])
        for a, b in zip(items, items[1:]):
            if (a.punch_type == "IN" and b.punch_type == "OUT"
                    and b.punched_at - a.punched_at < timedelta(minutes=RAPID_MINUTES)):
                add("rapid_cycle", b.punched_at, person, f"in {a.punched_at.astimezone(tz):%H:%M}, out {b.punched_at.astimezone(tz):%H:%M}")
        if day < today and items[-1].punch_type == "IN":
            add("no_exit", items[-1].punched_at, person, f"entered {items[-1].punched_at.astimezone(tz):%H:%M}, never left")
        if any(p.punch_type == "IN" for p in items) and latest_mark.get((sid, day)) == "absent":
            add("conflict", items[0].punched_at, person, f"{day:%d %b %Y}: the latest mark is absent")

    counts, last_seen = Counter(), {}
    for entry in AuditLog.objects.filter(school=school, action="KIOSK_NO_MATCH", created_at__gte=lo, created_at__lt=hi):
        key = (entry.object_id, entry.created_at.astimezone(tz).date())
        counts[key] += 1
        last_seen[key] = max(last_seen.get(key, entry.created_at), entry.created_at)
    names = {str(d.pk): d.name for d in RegisteredDevice.all_objects.filter(school=school)}
    for (device_id, day), n in counts.items():
        if n >= NO_MATCH_PER_DAY:
            add("unknown_faces", last_seen[(device_id, day)], f"Kiosk {names.get(device_id, device_id)}",
                f"{n} unrecognised faces on {day:%d %b %Y}")

    rows.sort(key=lambda r: r["when"], reverse=True)
    return {"rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}