import re
import secrets

from django.db import transaction
from django.utils import timezone

from apps.accounts.backends import normalize_phone, phone_candidates
from apps.accounts.models import Role, User

from .models import (
    AdmissionApplication, Enrollment, Guardian, StatusHistory, Student, StudentGuardian,
)


class StudentServiceError(Exception):
    pass


S = Student.Status

ALLOWED_TRANSITIONS = {
    S.ENROLLED.value: {S.SUSPENDED.value, S.TRANSFERRED.value, S.WITHDRAWN.value, S.ALUMNI.value},
    S.SUSPENDED.value: {S.ENROLLED.value, S.TRANSFERRED.value, S.WITHDRAWN.value},
    S.WITHDRAWN.value: {S.ENROLLED.value},
    S.TRANSFERRED.value: set(),
    S.ALUMNI.value: set(),
}


def active_student_count(school):
    return Student.all_objects.filter(
        school=school, status__in=Student.ACTIVE_STATUSES
    ).count()


def check_capacity(school):
    limit = school.plan.max_students
    if active_student_count(school) >= limit:
        raise StudentServiceError(f"Student limit of {limit} reached for your plan.")


def generate_admission_no(school):
    n = Student.all_objects.filter(school=school).count() + 1
    while Student.all_objects.filter(school=school, admission_no=f"ADM{n:05d}").exists():
        n += 1
    return f"ADM{n:05d}"


@transaction.atomic
def admit_student(*, student, school_class, section, roll_number=None, user=None):
    """student must be an unsaved Student with .school set."""
    school = student.school
    session = school.current_session
    if session is None:
        raise StudentServiceError("Set a current academic session first.")
    if school_class.school_id != school.pk or section.school_id != school.pk:
        raise StudentServiceError("Class and section must belong to this school.")
    if section.school_class_id != school_class.pk:
        raise StudentServiceError("The section does not belong to the selected class.")
    check_capacity(school)

    if not student.admission_no:
        student.admission_no = generate_admission_no(school)
    student.status = S.ENROLLED.value
    student.save()
    Enrollment.all_objects.create(
        school=school, student=student, session=session,
        school_class=school_class, section=section, roll_number=roll_number,
    )
    StatusHistory.all_objects.create(
        school=school, student=student, from_status="", to_status=S.ENROLLED.value,
        reason="Admitted", effective_date=student.admission_date, changed_by=user,
    )
    return student


@transaction.atomic
def change_status(*, student, new_status, reason, user, effective_date=None):
    allowed = ALLOWED_TRANSITIONS.get(student.status, set())
    if new_status not in allowed:
        raise StudentServiceError("This status change is not allowed.")
    reason = (reason or "").strip()
    if not reason:
        raise StudentServiceError("A reason is required.")
    old = student.status
    if new_status == S.ENROLLED.value and old not in Student.ACTIVE_STATUSES:
        check_capacity(student.school)
    student.status = new_status
    student.save(update_fields=["status", "updated_at"])
    StatusHistory.all_objects.create(
        school=student.school, student=student, from_status=old, to_status=new_status,
        reason=reason[:255], effective_date=effective_date or timezone.localdate(),
        changed_by=user,
    )
    return student


@transaction.atomic
def add_guardian(student, *, name, relation, phone, email="", occupation="", is_primary=False):
    """Reuses an existing guardian of the same school with the same phone (siblings)."""
    school = student.school
    phone = normalize_phone(phone)
    guardian = Guardian.all_objects.filter(
        school=school, phone__in=phone_candidates(phone)
    ).first()
    if guardian is None:
        guardian = Guardian.all_objects.create(
            school=school, name=name, phone=phone, email=email, occupation=occupation
        )
    link, created = StudentGuardian.all_objects.get_or_create(
        school=school, student=student, guardian=guardian,
        defaults={"relation": relation, "is_primary": is_primary},
    )
    if not created:
        link.relation = relation
        link.is_primary = is_primary
        link.save(update_fields=["relation", "is_primary", "updated_at"])
    if is_primary:
        StudentGuardian.all_objects.filter(school=school, student=student).exclude(
            pk=link.pk
        ).update(is_primary=False)
    return link


def create_guardian_login(guardian):
    """Creates a Parent user for the guardian. Returns (user, plain_password)."""
    if guardian.user_id:
        raise StudentServiceError("This guardian already has a login.")
    role = Role.all_objects.filter(school_id=guardian.school_id, code="parent").first()
    if role is None:
        raise StudentServiceError("The Parent role does not exist for this school.")
    if User.objects.filter(phone__in=phone_candidates(guardian.phone)).exists():
        raise StudentServiceError("A user with this phone number already exists.")
    digits = re.sub(r"\D", "", guardian.phone)
    username = "p" + digits
    if User.objects.filter(username__iexact=username).exists():
        raise StudentServiceError("The username " + username + " is already taken.")
    email = guardian.email
    if email and User.objects.filter(email__iexact=email).exists():
        email = ""
    password = secrets.token_urlsafe(9)
    with transaction.atomic():
        user = User(
            username=username, email=email, phone=guardian.phone,
            school=guardian.school, role=role,
        )
        user.set_password(password)
        user.save()
        guardian.user = user
        guardian.save(update_fields=["user", "updated_at"])
    return user, password


APPLICATION_TARGETS = {
    AdmissionApplication.Status.REVIEW.value,
    AdmissionApplication.Status.ACCEPTED.value,
    AdmissionApplication.Status.REJECTED.value,
}


def set_application_status(application, new_status):
    if application.status == AdmissionApplication.Status.ENROLLED.value:
        raise StudentServiceError("This applicant is already enrolled.")
    if new_status not in APPLICATION_TARGETS:
        raise StudentServiceError("Invalid status.")
    application.status = new_status
    application.save(update_fields=["status", "updated_at"])


@transaction.atomic
def convert_application(application, *, section, roll_number=None, user=None):
    if application.status != AdmissionApplication.Status.ACCEPTED.value:
        raise StudentServiceError("Only accepted applications can be enrolled.")
    student = Student(
        school=application.school,
        first_name=application.applicant_first_name,
        last_name=application.applicant_last_name,
        date_of_birth=application.date_of_birth,
        gender=application.gender,
        admission_date=timezone.localdate(),
    )
    admit_student(
        student=student, school_class=application.class_applied,
        section=section, roll_number=roll_number, user=user,
    )
    add_guardian(
        student, name=application.guardian_name, relation=application.guardian_relation,
        phone=application.guardian_phone, email=application.guardian_email, is_primary=True,
    )
    application.status = AdmissionApplication.Status.ENROLLED.value
    application.student = student
    application.save(update_fields=["status", "student", "updated_at"])
    return student


def promote_students(*, school, from_session, from_class, to_session, to_class, to_section):
    """Enrol ENROLLED students of from_class/from_session into to_session. Idempotent."""
    if from_session.pk == to_session.pk:
        raise StudentServiceError("Source and target sessions must differ.")
    if to_section.school_class_id != to_class.pk:
        raise StudentServiceError("The target section does not belong to the target class.")
    candidates = Student.all_objects.filter(
        school=school, status=S.ENROLLED.value,
        enrollments__session=from_session, enrollments__school_class=from_class,
    ).distinct()
    already = set(
        Enrollment.all_objects.filter(school=school, session=to_session)
        .values_list("student_id", flat=True)
    )
    new_rows = [
        Enrollment(school=school, student=s, session=to_session,
                   school_class=to_class, section=to_section)
        for s in candidates if s.pk not in already
    ]
    with transaction.atomic():
        Enrollment.all_objects.bulk_create(new_rows)
    created = len(new_rows)
    return created, candidates.count() - created