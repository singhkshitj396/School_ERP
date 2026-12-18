import csv
import io
import re
from datetime import date
from decimal import Decimal

from apps.academics.models import Section
from apps.attendance import services as attendance_services
from apps.exams import services as exam_services
from apps.fees import services as fee_services
from apps.fees.models import Invoice
from apps.hr.models import LeaveRequest, StaffProfile
from apps.students.models import Enrollment, Student, StudentGuardian

MAX_ROWS = 20000
ZERO = Decimal("0.00")
_NUMBER = re.compile(r"[+-]?\d[\d\s.\-]*")

STAFF_STATUSES = [
    ("active", "Currently employed"), ("on_leave", "On leave today"),
    ("left", "Left / separated"), ("all", "All"),
]
FEE_FILTERS = [
    ("paid", "Fees fully paid"), ("unpaid", "Unpaid or partly paid"), ("none", "No invoice"),
]


def safe_cell(value):
    """Blocks spreadsheet formula injection. Plain numbers and phone numbers are kept as they are."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        if value and value[0] in "=+-@\t\r" and not _NUMBER.fullmatch(value):
            return "'" + value
        return value
    if isinstance(value, date):
        return value.isoformat()
    return value


def fee_status(total, paid):
    if total is None:
        return "no_invoice"
    if total - paid <= 0:
        return "paid"
    return "partial" if paid > 0 else "unpaid"


# --------------------------------------------------------------- students ---
def student_table(school, *, class_id=None, status="", fee="", include_fees=False, session=None):
    """Returns (headers, rows, truncated). `session` defaults to the current session."""
    session = session or school.current_session
    qs = Student.all_objects.filter(school=school)
    if status in Student.Status.values:
        qs = qs.filter(status=status)
    if class_id:
        if session is None:
            qs = qs.none()
        else:
            qs = qs.filter(enrollments__session=session, enrollments__school_class_id=class_id)
    students = list(qs.distinct().order_by("first_name", "last_name", "pk")[:MAX_ROWS + 1])
    truncated = len(students) > MAX_ROWS
    students = students[:MAX_ROWS]

    selected, latest = {}, {}
    for e in Enrollment.all_objects.filter(school=school).select_related(
            "school_class", "section", "session").order_by("session__start_date", "id"):
        latest[e.student_id] = e
        if session is not None and e.session_id == session.pk:
            selected[e.student_id] = e
    guardians = {}
    for link in StudentGuardian.all_objects.filter(school=school).select_related(
            "guardian").order_by("-is_primary", "id"):
        guardians.setdefault(link.student_id, link)

    fees = {}
    if include_fees and session is not None:
        invoices = fee_services.with_paid(
            Invoice.all_objects.filter(school=school, session=session)
            .exclude(status=Invoice.Status.CANCELLED)
        )
        for inv in invoices:
            total, paid = fees.get(inv.student_id, (ZERO, ZERO))
            fees[inv.student_id] = (total + inv.total_amount, paid + inv.paid_sum)

    headers = ["Admission no", "Name", "Class", "Section", "Roll no", "Gender", "Date of birth",
               "Status", "Admission date", "Guardian", "Relation", "Guardian phone",
               "Class from session"]
    if include_fees:
        headers += ["Fees total", "Fees paid", "Fees balance", "Fee status"]
    rows = []
    for s in students:
        total, paid = fees.get(s.pk, (None, ZERO))
        state = fee_status(total, paid)
        if include_fees:
            if fee == "paid" and state != "paid":
                continue
            if fee == "unpaid" and state not in ("unpaid", "partial"):
                continue
            if fee == "none" and state != "no_invoice":
                continue
        e = selected.get(s.pk) or latest.get(s.pk)  # last known class for people who left
        link = guardians.get(s.pk)
        row = [
            s.admission_no, s.full_name,
            e.school_class.name if e else "", e.section.name if e else "",
            e.roll_number if e else "", s.get_gender_display(), s.date_of_birth,
            s.get_status_display(), s.admission_date,
            link.guardian.name if link else "", link.get_relation_display() if link else "",
            link.guardian.phone if link else "",
            e.session.name if e else "",
        ]
        if include_fees:
            row += [
                total if total is not None else "", paid if total is not None else "",
                (total - paid) if total is not None else "",
                state.replace("_", " "),
            ]
        rows.append(row)
    return headers, rows, truncated


# ------------------------------------------------------------------ staff ---
def staff_table(school, *, status="active", role_code=""):
    """Returns (headers, rows)."""
    today = attendance_services.local_today(school)
    profiles = {
        p.user_id: p for p in
        StaffProfile.all_objects.filter(school=school).select_related("user__role")
    }
    on_leave = set(
        LeaveRequest.all_objects.filter(
            school=school, status=LeaveRequest.Status.APPROVED,
            start_date__lte=today, end_date__gte=today,
        ).values_list("user_id", flat=True)
    )
    entries = []
    if status in ("active", "on_leave", "all"):
        for user in attendance_services.staff_queryset(school).select_related("role"):
            profile = profiles.get(user.pk)
            if profile is not None and not profile.is_active:
                continue
            if status == "on_leave" and user.pk not in on_leave:
                continue
            entries.append((user, profile, user.pk in on_leave))
    if status in ("left", "all"):
        for profile in profiles.values():
            if not profile.is_active:
                entries.append((profile.user, profile, False))
    if role_code:
        entries = [e for e in entries if e[0].role and e[0].role.code == role_code]
    entries.sort(key=lambda e: (e[0].first_name.lower(), e[0].username.lower()))

    headers = ["Employee code", "Name", "Username", "Role", "Designation", "Department",
               "Joining date", "Employment status", "On leave today", "Last working day",
               "Reason for leaving", "Phone", "Email"]
    rows = []
    for user, profile, leave_today in entries:
        rows.append([
            profile.employee_code if profile else "",
            user.get_full_name() or user.username, user.username,
            user.role.name if user.role else "",
            profile.designation if profile else "", profile.department if profile else "",
            profile.joining_date if profile else "",
            profile.get_employment_status_display() if profile else "No profile",
            leave_today, profile.left_on if profile else "",
            profile.left_reason if profile else "", user.phone or "", user.email,
        ])
    return headers, rows


# ----------------------------------------------------------------- toppers ---
def competition_ranks(values):
    """Equal values share a rank (1, 1, 3). Returns ranks in the same order as `values`."""
    first = {}
    for position, value in enumerate(sorted(values, reverse=True), start=1):
        first.setdefault(value, position)
    return [first[v] for v in values]


def toppers_table(school, exam, *, class_id=None, top_n=10):
    """Passed students of one exam, ranked. Returns (headers, rows)."""
    sections = Section.all_objects.filter(school=school).select_related("school_class")
    if class_id:
        sections = sections.filter(school_class_id=class_id)
    entries = []
    for section in sections:
        exam_subjects, results = exam_services.section_results(exam, section)
        if not exam_subjects:
            continue
        for r in results:
            if r["result"] == "pass" and r["percentage"] is not None:
                entries.append((section, r))

    overall = competition_ranks([r["percentage"] for _s, r in entries])
    by_class = {}
    for index, (section, r) in enumerate(entries):
        by_class.setdefault(section.school_class_id, []).append(index)
    class_rank = {}
    for indexes in by_class.values():
        ranks = competition_ranks([entries[i][1]["percentage"] for i in indexes])
        for i, rank in zip(indexes, ranks):
            class_rank[i] = rank

    ordered = sorted(
        range(len(entries)),
        key=lambda i: (entries[i][0].school_class.display_order, entries[i][0].school_class.name,
                       class_rank[i], entries[i][1]["student"].full_name),
    )
    headers = ["Class rank", "Overall rank", "Admission no", "Name", "Class", "Section",
               "Total", "Out of", "Percentage", "Grade"]
    rows = []
    for i in ordered:
        if class_rank[i] > top_n:
            continue
        section, r = entries[i]
        rows.append([
            class_rank[i], overall[i], r["student"].admission_no, r["student"].full_name,
            section.school_class.name, section.name, r["total"], r["total_max"],
            r["percentage"], r["grade"],
        ])
    return headers, rows


# ---------------------------------------------------------------- writers ---
def to_csv_bytes(headers, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([safe_cell(h) for h in headers])
    for row in rows:
        writer.writerow([safe_cell(c) for c in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def to_xlsx_bytes(title, headers, rows):
    """Raises ImportError if openpyxl is not installed."""
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title=title[:31])
    ws.append([safe_cell(h) for h in headers])
    for row in rows:
        ws.append([safe_cell(c) for c in row])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()