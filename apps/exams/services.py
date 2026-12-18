from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from apps.academics.models import Section, SubjectAssignment
from apps.students.models import Enrollment

from .models import ExamSubject, GradeBand, MarkEntry

CENT = Decimal("0.01")

DEFAULT_BANDS = [
    ("A1", 91, "Outstanding"), ("A2", 81, "Excellent"), ("B1", 71, "Very good"),
    ("B2", 61, "Good"), ("C1", 51, "Fair"), ("C2", 41, "Satisfactory"),
    ("D", 33, "Needs improvement"), ("E", 0, "Fail"),
]


class ExamError(Exception):
    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


# ------------------------------------------------------------------ grades ---
def create_default_bands(school):
    """Creates the default scale only if the school has no bands. Returns how many were made."""
    if GradeBand.all_objects.filter(school=school).exists():
        return 0
    GradeBand.all_objects.bulk_create([
        GradeBand(school=school, grade=g, min_percent=Decimal(str(m)), remark=r)
        for g, m, r in DEFAULT_BANDS
    ])
    return len(DEFAULT_BANDS)


def grade_for(percent, bands):
    """bands must be sorted by min_percent, highest first. Returns a band or None."""
    for band in bands:
        if percent >= band.min_percent:
            return band
    return None


def percent_of(marks, max_marks):
    return (marks / max_marks * 100).quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ result ---
def compute_result(exam_subjects, marks_by_subject, bands):
    """
    exam_subjects: list of ExamSubject; marks_by_subject: {exam_subject_id: MarkEntry}.
    Absent counts as 0 marks and a failed subject. Missing marks make the result 'pending'.
    """
    rows = []
    total = Decimal("0")
    total_max = Decimal("0")
    pending = not exam_subjects
    failed = False
    for es in exam_subjects:
        entry = marks_by_subject.get(es.pk)
        total_max += es.max_marks
        row = {"exam_subject": es, "max": es.max_marks, "marks": None, "absent": False,
               "percent": None, "grade": "", "status": "pending"}
        if entry is None or (entry.marks is None and not entry.is_absent):
            pending = True
        elif entry.is_absent:
            row["absent"] = True
            row["status"] = "absent"
            failed = True
        else:
            row["marks"] = entry.marks
            row["percent"] = percent_of(entry.marks, es.max_marks)
            band = grade_for(row["percent"], bands)
            row["grade"] = band.grade if band else "-"
            row["status"] = "pass" if entry.marks >= es.pass_marks else "fail"
            total += entry.marks
            if row["status"] == "fail":
                failed = True
        rows.append(row)

    result = {
        "rows": rows, "total": total, "total_max": total_max,
        "percentage": None, "grade": "", "remark": "",
        "result": "pending" if pending else ("fail" if failed else "pass"),
    }
    if not pending and total_max > 0:
        result["percentage"] = percent_of(total, total_max)
        band = grade_for(result["percentage"], bands)
        result["grade"] = band.grade if band else "-"
        result["remark"] = band.remark if band else ""
    return result


def _bands(school_id):
    return list(GradeBand.all_objects.filter(school_id=school_id).order_by("-min_percent"))


def section_enrollments(exam, section, only_enrolled=False):
    qs = Enrollment.all_objects.filter(
        school_id=exam.school_id, session=exam.session, section=section
    ).select_related("student")
    if only_enrolled:
        qs = qs.filter(student__status="enrolled")
    return list(qs.order_by("roll_number", "student__first_name", "student_id"))


def section_results(exam, section):
    """Returns (exam_subjects, results) for one section."""
    exam_subjects = list(
        ExamSubject.all_objects.filter(exam=exam, school_class=section.school_class)
        .select_related("subject").order_by("subject__name")
    )
    enrollments = section_enrollments(exam, section)
    by_student = {}
    for m in MarkEntry.all_objects.filter(
        exam_subject__in=exam_subjects, student_id__in=[e.student_id for e in enrollments]
    ):
        by_student.setdefault(m.student_id, {})[m.exam_subject_id] = m
    bands = _bands(exam.school_id)
    results = []
    for e in enrollments:
        res = compute_result(exam_subjects, by_student.get(e.student_id, {}), bands)
        res["enrollment"] = e
        res["student"] = e.student
        results.append(res)
    return exam_subjects, results


def student_report(exam, student):
    """Report for one student, or None if the student has no enrollment in the exam's session."""
    enrollment = (
        Enrollment.all_objects.filter(
            school_id=exam.school_id, student=student, session=exam.session
        ).select_related("school_class", "section").first()
    )
    if enrollment is None:
        return None
    exam_subjects = list(
        ExamSubject.all_objects.filter(exam=exam, school_class=enrollment.school_class)
        .select_related("subject").order_by("subject__name")
    )
    marks = {
        m.exam_subject_id: m
        for m in MarkEntry.all_objects.filter(exam_subject__in=exam_subjects, student=student)
    }
    res = compute_result(exam_subjects, marks, _bands(exam.school_id))
    res["enrollment"] = enrollment
    return res


# ------------------------------------------------------------ marks entry ---
def entry_sections(user, exam_subject):
    qs = Section.all_objects.filter(
        school_id=exam_subject.school_id, school_class_id=exam_subject.school_class_id
    ).select_related("school_class")
    if user.has_erp_perm("exams.manage"):
        return qs
    taught = SubjectAssignment.all_objects.filter(
        school_id=exam_subject.school_id, teacher=user, subject_id=exam_subject.subject_id
    ).values_list("section_id", flat=True)
    return qs.filter(pk__in=list(taught))


def can_enter_marks(user, exam_subject, section):
    if section.school_class_id != exam_subject.school_class_id:
        return False
    if user.has_erp_perm("exams.manage"):
        return True
    return SubjectAssignment.all_objects.filter(
        school_id=exam_subject.school_id, teacher=user,
        subject_id=exam_subject.subject_id, section=section,
    ).exists()


def parse_marks(raw, max_marks):
    """Returns a Decimal in [0, max_marks] with 2 places, or raises ValueError."""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError("not a number")
    if not value.is_finite() or value < 0 or value > max_marks:
        raise ValueError("out of range")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def save_marks(exam_subject, section, entries, user):
    """
    entries: {student_id: (raw_marks_string, is_absent)}.
    Validates everything first; writes nothing if any row is invalid.
    A blank row without 'absent' removes any stored mark. Returns the number of changes.
    """
    exam = exam_subject.exam
    if exam.is_published:
        raise ExamError("Results are published. Unpublish the exam before changing marks.")
    if section.school_class_id != exam_subject.school_class_id:
        raise ExamError("This section does not belong to the class of the exam subject.")

    enrollments = section_enrollments(exam, section, only_enrolled=True)
    names = {e.student_id: e.student.full_name for e in enrollments}
    errors = []
    parsed = {}
    for sid, (raw, absent) in entries.items():
        if sid not in names:
            errors.append("A student is not enrolled in this section.")
            continue
        raw = (raw or "").strip()
        if absent and raw:
            errors.append(f"{names[sid]}: leave the marks empty when the student is absent.")
        elif absent:
            parsed[sid] = (None, True)
        elif raw == "":
            parsed[sid] = (None, False)
        else:
            try:
                parsed[sid] = (parse_marks(raw, exam_subject.max_marks), False)
            except ValueError:
                errors.append(
                    f"{names[sid]}: marks must be a number from 0 to {exam_subject.max_marks}."
                )
    if errors:
        raise ExamError(errors)

    existing = {
        m.student_id: m
        for m in MarkEntry.all_objects.filter(exam_subject=exam_subject, student_id__in=list(parsed))
    }
    changed = 0
    for sid, (marks, absent) in parsed.items():
        current = existing.get(sid)
        if marks is None and not absent:
            if current is not None:
                current.delete()
                changed += 1
        elif current is None:
            MarkEntry.all_objects.create(
                school_id=exam.school_id, exam_subject=exam_subject, student_id=sid,
                marks=marks, is_absent=absent, entered_by=user,
            )
            changed += 1
        elif current.marks != marks or current.is_absent != absent:
            current.marks = marks
            current.is_absent = absent
            current.entered_by = user
            current.save()
            changed += 1
    return changed