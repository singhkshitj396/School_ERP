import calendar
from collections import Counter
from datetime import date
from decimal import Decimal
from apps.transport import services as transport_services
from django.db.models import Count, Sum
from django.db.models.functions import ExtractYear, TruncMonth
from apps.inventory import services as inventory_services
from apps.academics.models import Section
from apps.attendance import services as att
from apps.attendance.models import StudentAttendanceMark
from apps.exams import services as exam_services
from apps.exams.models import Exam
from apps.fees import services as fee_services
from apps.fees.models import Invoice, InvoiceLine, Payment
from apps.hr import services as hr_services
from apps.hr.models import LeaveRequest, StaffProfile
from apps.students.models import Enrollment, Student
from apps.library import services as library_services
from . import charts
from apps.hostel import services as hostel_services

ZERO = Decimal("0.00")
PERIODS = [("today", "Today"), ("month", "This month"), ("year", "This year")]
COLORS = {
    "Present": "#10b981", "Absent": "#ef4444", "Late": "#f59e0b", "On leave": "#2563eb",
    "Not marked": "#94a3b8", "Half day": "#f59e0b", "Incomplete": "#8b5cf6",
    "Collected": "#10b981", "Pending": "#ef4444", "Online": "#2563eb", "Offline": "#f59e0b",
    "Pass": "#10b981", "Fail": "#ef4444",
    "On time": "#10b981", "Overdue": "#ef4444",
    "Occupied": "#2563eb", "Free": "#10b981",
}


def period_range(school, period):
    today = att.local_today(school)
    if period == "month":
        return today.replace(day=1), today
    if period == "year":
        return date(today.year, 1, 1), today
    return today, today


# --------------------------------------------------------------- students ---
def enrolled_count(school):
    return Student.all_objects.filter(school=school, status=Student.Status.ENROLLED).count()


def students_by_class(school):
    session = school.current_session
    if session is None:
        return []
    rows = (
        Enrollment.all_objects.filter(
            school=school, session=session, student__status=Student.Status.ENROLLED)
        .values("school_class__name", "school_class__display_order")
        .annotate(n=Count("id"))
        .order_by("school_class__display_order", "school_class__name")
    )
    return [(r["school_class__name"], r["n"]) for r in rows]


def student_attendance(school, start, end, include_unmarked=False):
    latest = {}
    marks = (
        StudentAttendanceMark.all_objects.filter(school=school, date__gte=start, date__lte=end)
        .order_by("id").values_list("student_id", "date", "status")
    )
    for student_id, day, status in marks:
        latest[(student_id, day)] = status  # a later correction replaces the earlier mark
    counts = Counter(latest.values())
    items = [("Present", counts["present"]), ("Absent", counts["absent"]),
             ("Late", counts["late"]), ("On leave", counts["leave"])]
    if include_unmarked:
        marked = {student_id for student_id, _d in latest}
        items.append(("Not marked", max(0, enrolled_count(school) - len(marked))))
    return items


def admissions_by_year(school):
    rows = (
        Student.all_objects.filter(school=school)
        .annotate(y=ExtractYear("admission_date")).values("y")
        .annotate(n=Count("id")).order_by("y")
    )
    return [(str(r["y"]), r["n"]) for r in rows][-8:]


# ------------------------------------------------------------------ staff ---
def staff_attendance(school, start, end):
    cfg = att.get_settings(school)
    tz = att.school_tz(school)
    profiles = {p.user_id: p for p in StaffProfile.all_objects.filter(school=school)}
    users = [
        u for u in att.staff_queryset(school)
        if not (u.pk in profiles and not profiles[u.pk].track_attendance)
    ]
    holidays = hr_services.holiday_dates(school, start, end)
    # days = [d for d in hr_services.iter_dates(start, end) if hr_services.is_working_day(d, holidays)]
    offs = hr_services.weekly_offs(school)

    days = [
        d for d in hr_services.iter_dates(start, end)
        if hr_services.is_working_day(d, holidays, offs)
    ]
    counts = Counter()
    if users and days:
        ids = [u.pk for u in users]
        leave = set()
        for lr in LeaveRequest.all_objects.filter(
                school=school, user_id__in=ids, status=LeaveRequest.Status.APPROVED,
                start_date__lte=end, end_date__gte=start, is_half_day=False,):
            for d in hr_services.iter_dates(max(lr.start_date, start), min(lr.end_date, end)):
                leave.add((lr.user_id, d))
        punches = {}
        window_start = att.day_bounds(school, start)[0]
        window_end = att.day_bounds(school, end)[1]
        for punch in att.valid_punches(school).filter(
                user_id__in=ids, punched_at__gte=window_start, punched_at__lt=window_end):
            punches.setdefault((punch.user_id, punch.punched_at.astimezone(tz).date()), []).append(punch)
        for user in users:
            joined = profiles[user.pk].joining_date if user.pk in profiles else None
            for d in days:
                if joined and d < joined:
                    continue
                if (user.pk, d) in leave:
                    counts["on_leave"] += 1
                    continue
                counts[att.summarize(punches.get((user.pk, d), []), cfg, tz)["status"]] += 1
    return [("Present", counts["present"]), ("Half day", counts["half_day"]),
            ("Incomplete", counts["incomplete"]), ("On leave", counts["on_leave"]),
            ("Absent", counts["absent"])]


# ------------------------------------------------------------------- fees ---
def fee_stats(school, session):
    if session is None:
        return None
    invoices = list(fee_services.with_paid(
        Invoice.all_objects.filter(school=school, session=session)
        .exclude(status=Invoice.Status.CANCELLED)))
    billed = sum((i.total_amount for i in invoices), ZERO)
    collected = sum((i.paid_sum for i in invoices), ZERO)
    late = (
        InvoiceLine.all_objects.filter(school=school, invoice__session=session, is_late_fee=True)
        .exclude(invoice__status=Invoice.Status.CANCELLED).aggregate(s=Sum("amount"))["s"] or ZERO
    )
    online = offline = ZERO
    methods = (
        Payment.all_objects.filter(school=school, voided_at__isnull=True, invoice__session=session)
        .values("method").annotate(t=Sum("amount")).order_by("method")
    )
    for row in methods:
        if row["method"] == Payment.Method.ONLINE:
            online += row["t"]
        else:
            offline += row["t"]
    return {"billed": billed, "collected": collected, "pending": max(billed - collected, ZERO),
            "late_fees": late, "online": online, "offline": offline}


def monthly_collection(school, today):
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    first = date(months[0][0], months[0][1], 1)
    totals = {}
    rows = (
        Payment.all_objects.filter(school=school, voided_at__isnull=True, paid_on__gte=first)
        .annotate(mo=TruncMonth("paid_on")).values("mo").annotate(t=Sum("amount")).order_by("mo")
    )
    for row in rows:
        totals[(row["mo"].year, row["mo"].month)] = row["t"]
    return [(f"{calendar.month_abbr[m]} {str(y)[2:]}", float(totals.get((y, m), 0)))
            for y, m in months]


# ------------------------------------------------------------------ exams ---
def exam_stats(school, exam):
    totals = {"pass": 0, "fail": 0, "pending": 0}
    by_class = {}
    for section in Section.all_objects.filter(school=school).select_related("school_class"):
        subjects, results = exam_services.section_results(exam, section)
        if not subjects:
            continue
        for r in results:
            totals[r["result"]] += 1
            if r["result"] in ("pass", "fail"):
                entry = by_class.setdefault(section.school_class.name, [0, 0])
                entry[1] += 1
                if r["result"] == "pass":
                    entry[0] += 1
    rates = [(name, round(100.0 * p / t, 1)) for name, (p, t) in by_class.items()]
    return {"totals": totals, "by_class": rates}


# ------------------------------------------------------------------ build ---
def _bar(title, items, note=""):
    return {"title": title, "kind": "bar", "chart": charts.bar_chart(items), "note": note}


def _pie(title, items, note=""):
    return {"title": title, "kind": "pie", "note": note,
            "chart": charts.pie_chart([(l, v, COLORS.get(l)) for l, v in items])}


def _money(value):
    return f"{value:,.2f}"


def build(request, school):
    user = request.user
    period = request.GET.get("period", "today")
    if period not in dict(PERIODS):
        period = "today"
    start, end = period_range(school, period)
    today = att.local_today(school)
    span = f"{start}" if start == end else f"{start} to {end}"
    cards, graphs = [], []

    if user.has_erp_perm("students.view"):
        cards.append(("Enrolled students", enrolled_count(school)))
        graphs.append(_bar("Students by class", students_by_class(school),
                           note="Current session, enrolled students"))
        graphs.append(_pie("Student attendance",
                           student_attendance(school, start, end, include_unmarked=period == "today"),
                           note=span))
        graphs.append(_bar("Admissions per year", admissions_by_year(school)))
    if user.has_erp_perm("hr.view"):
        cards.append(("Employed staff",
                      StaffProfile.all_objects.filter(school=school, is_active=True).count()))
    if user.has_erp_perm("attendance.view_staff"):
        graphs.append(_pie("Staff attendance", staff_attendance(school, start, end),
                           note=f"{span} (working days only)"))

    if user.has_erp_perm("fees.view"):
        stats = fee_stats(school, school.current_session)
        if stats is not None:
            cards += [("Fees billed", _money(stats["billed"])),
                      ("Fees collected", _money(stats["collected"])),
                      ("Fees pending", _money(stats["pending"])),
                      ("Late fees billed", _money(stats["late_fees"]))]
            graphs.append(_pie("Fee collection", [("Collected", stats["collected"]),
                                                  ("Pending", stats["pending"])],
                               note="Current session"))
            graphs.append(_pie("Online vs offline payments", [("Online", stats["online"]),
                                                              ("Offline", stats["offline"])],
                               note="Current session, valid payments"))
        graphs.append(_bar("Monthly collection", monthly_collection(school, today),
                           note="Last 12 months, all payments received"))
    
    if user.has_erp_perm("hostel.view"):
        h = hostel_services.dashboard_stats(school)
        cards += [("Hostel residents", h["residents"])]
        graphs.append(_pie("Hostel beds", [("Occupied", h["residents"]), ("Free", h["free"])],
                           note="Active rooms"))

    if user.has_erp_perm("inventory.view"):
        inv = inventory_services.dashboard_stats(school)
        cards += [("Low stock items", inv["low"]), ("Assets under repair", inv["repair"])]

    if user.has_erp_perm("transport.view"):
        t = transport_services.dashboard_stats(school)
        cards += [("Trips today", t["trips"]), ("Vehicle documents due", t["docs_due"]),
                  ("Open SOS alerts", t["sos_open"])]
                  
    if user.has_erp_perm("library.view"):
        lib = library_services.dashboard_stats(school)
        cards += [("Books out", lib["out"]), ("Overdue books", lib["overdue"]),
                  ("Library fines due", _money(lib["fines_due"]))]
        graphs.append(_pie("Library: books out", [("On time", lib["out"] - lib["overdue"]),
                                                  ("Overdue", lib["overdue"])], note="Today"))

    exams, selected = [], None
    if user.has_erp_perm("exams.view"):
        exams = list(Exam.all_objects.filter(school=school).select_related("session")
                     .order_by("-session__start_date", "name"))
        raw = request.GET.get("exam", "").strip()
        if raw.isdigit():
            selected = next((e for e in exams if e.pk == int(raw)), None)
        if selected is None and exams:
            selected = next((e for e in exams if e.is_published), exams[0])
        if selected is not None:
            stats = exam_stats(school, selected)
            note = f"{selected.name} ({selected.session.name})"
            if not selected.is_published:
                note += ", not published yet"
            totals = stats["totals"]
            graphs.append(_pie("Exam results", [("Pass", totals["pass"]), ("Fail", totals["fail"]),
                                                ("Pending", totals["pending"])], note=note))
            graphs.append(_bar("Class-wise pass rate (%)", stats["by_class"], note=note))

    return {"period": period, "period_choices": PERIODS, "cards": cards, "charts": graphs,
            "exams": exams, "selected_exam": selected}