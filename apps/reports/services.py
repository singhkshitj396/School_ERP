import calendar
from collections import Counter, defaultdict
from datetime import date

from django.db import transaction
from django.db.models import Count

from apps.attendance.models import StudentAttendanceMark
from apps.fees.models import Invoice
from apps.hostel import services as hostel_services
from apps.hostel.models import Allocation
from apps.idcards import services as card_services
from apps.idcards.models import IDCard
from apps.library.models import Loan
from apps.students import services as student_services
from apps.students.models import Enrollment, Student, StudentGuardian
from apps.transport.models import StudentTransport

PRESENT, LATE, ABSENT, LEAVE = "present", "late", "absent", "leave"


class ReportError(Exception):
    pass


def month_bounds(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _pct(attended, marked):
    return None if not marked else round(100 * attended / marked, 1)


def _latest(school, start, end, **filters):
    """The latest mark of each student and day (a later correction replaces the earlier mark)."""
    latest = {}
    marks = (StudentAttendanceMark.all_objects.filter(school=school, date__gte=start, date__lte=end, **filters)
             .order_by("id").values_list("student_id", "date", "status"))
    for student_id, day, status in marks:
        latest[(student_id, day)] = status
    return latest


def _row(counts):
    marked = counts[PRESENT] + counts[LATE] + counts[ABSENT]
    return {"present": counts[PRESENT], "late": counts[LATE], "absent": counts[ABSENT], "leave": counts[LEAVE],
            "marked": marked, "pct": _pct(counts[PRESENT] + counts[LATE], marked)}


def class_register(school, section, start, end, threshold):
    session = school.current_session
    if session is None:
        return {"rows": [], "days_taken": 0}
    enrollments = list(
        Enrollment.all_objects.filter(school=school, session=session, section=section,
                                      student__status=Student.Status.ENROLLED)
        .select_related("student").order_by("roll_number", "student__first_name", "student_id"))
    latest = _latest(school, start, end, student__enrollments__session=session,
                     student__enrollments__section=section)
    counts, days = defaultdict(Counter), set()
    ids = {e.student_id for e in enrollments}
    for (student_id, day), status in latest.items():
        days.add(day)
        if student_id in ids:
            counts[student_id][status] += 1
    rows = []
    for e in enrollments:
        row = _row(counts[e.student_id])
        row.update(student=e.student, roll=e.roll_number, name=e.student.full_name,
                   adm_no=e.student.admission_no, not_marked=max(len(days) - sum(counts[e.student_id].values()), 0))
        row["low"] = row["pct"] is not None and row["pct"] < threshold
        rows.append(row)
    return {"rows": rows, "days_taken": len(days)}


def low_attendance(school, start, end, threshold, min_days, class_id=None):
    session = school.current_session
    if session is None:
        return []
    qs = Enrollment.all_objects.filter(school=school, session=session, student__status=Student.Status.ENROLLED)
    if class_id:
        qs = qs.filter(school_class_id=class_id)
    by_student = {e.student_id: e for e in qs.select_related("student", "school_class", "section")}
    counts = defaultdict(Counter)
    for (student_id, _day), status in _latest(school, start, end).items():
        if student_id in by_student:
            counts[student_id][status] += 1
    rows = []
    for student_id, e in by_student.items():
        row = _row(counts[student_id])
        if row["marked"] < min_days or row["pct"] >= threshold:
            continue
        row.update(student_id=student_id, name=e.student.full_name, adm_no=e.student.admission_no,
                   class_label=f"{e.school_class.name}-{e.section.name}", guardian_name="", guardian_phone="")
        rows.append(row)
    ids = [r["student_id"] for r in rows]
    primary = {}
    for i in range(0, len(ids), 500):
        links = (StudentGuardian.all_objects.filter(school=school, student_id__in=ids[i:i + 500])
                 .select_related("guardian").order_by("-is_primary", "id"))
        for link in links:
            primary.setdefault(link.student_id, link.guardian)
    for row in rows:
        guardian = primary.get(row["student_id"])
        if guardian:
            row["guardian_name"], row["guardian_phone"] = guardian.name, guardian.phone
    rows.sort(key=lambda r: (r["pct"], r["name"]))
    return rows


# ------------------------------------------------------------- graduation ---
def _base(school, session, school_class):
    return Student.all_objects.filter(
        school=school, status=Student.Status.ENROLLED,
        enrollments__session=session, enrollments__school_class=school_class)


def class_counts(school):
    session = school.current_session
    if session is None:
        return {}
    rows = (Enrollment.all_objects.filter(school=school, session=session, student__status=Student.Status.ENROLLED)
            .values("school_class_id").annotate(n=Count("id")).order_by())
    return {r["school_class_id"]: r["n"] for r in rows}


def preview_graduation(school, school_class):
    session = school.current_session
    if session is None:
        raise ReportError("Set a current academic session first.")
    ids = _base(school, session, school_class).values("pk")
    return {
        "students": ids.count(),
        "loans": Loan.all_objects.filter(school=school, closed_on__isnull=True, student__in=ids)
                 .values("student").distinct().count(),
        "unpaid": Invoice.all_objects.filter(school=school, student__in=ids)
                  .exclude(status__in=[Invoice.Status.PAID, Invoice.Status.CANCELLED])
                  .values("student").distinct().count(),
        "hostel": Allocation.all_objects.filter(school=school, end_date__isnull=True, student__in=ids).count(),
        "transport": StudentTransport.all_objects.filter(school=school, student__in=ids).count(),
    }


def graduate_class(*, school, school_class, reason, cleanup, user):
    session = school.current_session
    if session is None:
        raise ReportError("Set a current academic session first.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ReportError("Enter a reason, for example 'Completed the final class'.")
    students = list(_base(school, session, school_class).order_by("first_name", "pk"))
    result = {"graduated": 0, "failed": [], "hostel": 0, "transport": 0, "cards": 0}
    for student in students:
        try:
            with transaction.atomic():
                student_services.change_status(student=student, new_status="alumni", reason=reason, user=user)
                if cleanup:
                    for allocation in Allocation.all_objects.filter(student=student, end_date__isnull=True):
                        hostel_services.vacate(allocation, reason="Graduated")
                        result["hostel"] += 1
                    removed, _detail = StudentTransport.all_objects.filter(student=student).delete()
                    result["transport"] += removed
                    for card in IDCard.all_objects.filter(school=school, kind="student", student=student,
                                                          revoked_at__isnull=True):
                        card_services.revoke_card(card, reason="Graduated")
                        result["cards"] += 1
        except (student_services.StudentServiceError, hostel_services.HostelError,
                card_services.CardError) as exc:
            result["failed"].append((student.full_name, str(exc)))
            continue
        result["graduated"] += 1
    return result