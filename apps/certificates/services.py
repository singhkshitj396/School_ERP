import secrets
from datetime import date

from django.db import transaction
from django.utils import timezone

from apps.fees import services as fee_services
from apps.students.models import Enrollment, Student, StudentGuardian

from .models import Certificate

Kind = Certificate.Kind
PREFIX = {Kind.BONAFIDE: "BON", Kind.CHARACTER: "CHR", Kind.TRANSFER: "TC"}
CONDUCT = ["Excellent", "Very good", "Good", "Satisfactory"]


class CertificateError(Exception):
    pass


def latest_enrollment(school, student):
    return (Enrollment.all_objects.filter(school=school, student=student)
            .select_related("school_class", "section", "session")
            .order_by("-session__start_date", "-id").first())


def build_snapshot(school, student, enrollment):
    links = list(StudentGuardian.all_objects.filter(school=school, student=student)
                 .select_related("guardian").order_by("-is_primary", "id"))

    def named(relation):
        return next((l.guardian.name for l in links if l.relation == relation), "")

    return {
        "name": student.full_name,
        "father": named("father"),
        "mother": named("mother"),
        "guardian": links[0].guardian.name if links else "",
        "dob": student.date_of_birth.isoformat() if student.date_of_birth else "",
        "gender": student.gender,
        "admission_no": student.admission_no,
        "admission_date": student.admission_date.isoformat() if student.admission_date else "",
        "class_name": enrollment.school_class.name,
        "section_name": enrollment.section.name,
        "session_name": enrollment.session.name,
    }


@transaction.atomic
def issue_certificate(*, school, kind, admission_no, by, purpose="", conduct="", leaving_date=None,
                      leaving_reason="", remarks=""):
    if kind not in Kind.values:
        raise CertificateError("Choose a certificate type.")
    student = Student.all_objects.filter(
        school=school, admission_no__iexact=(admission_no or "").strip()).first()
    if student is None:
        raise CertificateError("No student has this admission number.")
    today = fee_services.local_today(school)
    purpose = (purpose or "").strip()[:200]
    if kind == Kind.BONAFIDE:
        if student.status != Student.Status.ENROLLED:
            raise CertificateError("A bonafide certificate is only for currently enrolled students.")
        if not purpose:
            raise CertificateError("Enter what the bonafide certificate is for.")
    if kind in (Kind.CHARACTER, Kind.TRANSFER) and conduct not in CONDUCT:
        raise CertificateError("Choose the conduct grade.")
    if kind == Kind.TRANSFER:
        if leaving_date is None:
            raise CertificateError("Enter the date of leaving.")
        if leaving_date > today:
            raise CertificateError("The date of leaving cannot be in the future.")
        if Certificate.all_objects.filter(student=student, kind=Kind.TRANSFER, revoked_at__isnull=True).exists():
            raise CertificateError("This student already has a transfer certificate. Revoke it first.")
    enrollment = latest_enrollment(school, student)
    if enrollment is None:
        raise CertificateError("This student has no class record.")
    number = fee_services.next_number(school, f"cert_{kind}")
    return Certificate.all_objects.create(
        school=school, kind=kind, student=student, serial_no=f"{PREFIX[kind]}/{number:05d}",
        token=secrets.token_urlsafe(32), issued_on=today, data=build_snapshot(school, student, enrollment),
        purpose=purpose if kind == Kind.BONAFIDE else "", conduct=conduct if kind != Kind.BONAFIDE else "",
        leaving_date=leaving_date if kind == Kind.TRANSFER else None,
        leaving_reason=(leaving_reason or "").strip()[:200] if kind == Kind.TRANSFER else "",
        remarks=(remarks or "").strip()[:255], issued_by=by)


@transaction.atomic
def revoke_certificate(cert, *, reason):
    cert = Certificate.all_objects.select_for_update().get(pk=cert.pk)
    reason = (reason or "").strip()
    if cert.revoked_at is not None:
        raise CertificateError("This certificate is already revoked.")
    if not reason:
        raise CertificateError("A reason is required.")
    cert.revoked_at = timezone.now()
    cert.revoked_reason = reason[:255]
    cert.save(update_fields=["revoked_at", "revoked_reason", "updated_at"])
    return cert


def _pretty(iso):
    try:
        return date.fromisoformat(iso).strftime("%d %B %Y")
    except (TypeError, ValueError):
        return ""


def display_context(cert):
    d = cert.data
    gender = d.get("gender")
    return {
        "name": d.get("name", ""),
        "word": {"M": "son of", "F": "daughter of"}.get(gender, "ward of"),
        "pronoun": {"M": "his", "F": "her"}.get(gender, "their"),
        "parent": d.get("father") or d.get("guardian") or d.get("mother") or "",
        "mother": d.get("mother", ""),
        "dob": _pretty(d.get("dob")),
        "admission_no": d.get("admission_no", ""),
        "admission_date": _pretty(d.get("admission_date")),
        "class_label": f"{d.get('class_name', '')}-{d.get('section_name', '')}",
        "session": d.get("session_name", ""),
    }