import hashlib
import logging
import secrets

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.db.models import Q

from apps.communication.models import Notification
from apps.students.models import Guardian, Student
from apps.attendance import services as attendance_services
from apps.attendance.models import AttendancePunch
from apps.audit.services import log as audit_log

from . import crypto, matching
from .models import FaceTemplate, RegisteredDevice

logger = logging.getLogger(__name__)
MAX_TEMPLATES_PER_PERSON = 5


class BiometricError(Exception):
    pass


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register_device(school, name, user):
    token = "kd_" + secrets.token_urlsafe(32)
    device = RegisteredDevice.all_objects.create(
        school=school, name=name, token_hash=hash_token(token), created_by=user
    )
    return device, token


def authenticate_device(token):
    if not token:
        return None
    device = (
        RegisteredDevice.all_objects.select_related("school")
        .filter(token_hash=hash_token(token), is_active=True, school__is_active=True).first()
    )
    if device is not None:
        RegisteredDevice.all_objects.filter(pk=device.pk).update(last_seen_at=timezone.now())
    return device


@transaction.atomic
def enroll(*, user, embeddings, model_name, consent, recorded_by):
    if consent is not True:
        raise BiometricError("The person's consent is required.")
    if user.school_id is None or not attendance_services.staff_queryset(user.school).filter(pk=user.pk).exists():
        raise BiometricError("This account cannot be enrolled.")
    model_name = (model_name or "").strip()[:50]
    if not model_name:
        raise BiometricError("The model name is required.")
    if not isinstance(embeddings, list) or not 1 <= len(embeddings) <= MAX_TEMPLATES_PER_PERSON:
        raise BiometricError(f"Send 1 to {MAX_TEMPLATES_PER_PERSON} embeddings.")
    try:
        vectors = [matching.validate_vector(e) for e in embeddings]
    except ValueError:
        raise BiometricError("An embedding is invalid.")
    dimension = len(vectors[0])
    if any(len(v) != dimension for v in vectors):
        raise BiometricError("All embeddings must have the same length.")
    existing = list(FaceTemplate.all_objects.filter(user=user, is_active=True))
    if len(existing) + len(vectors) > MAX_TEMPLATES_PER_PERSON:
        raise BiometricError("Too many templates. Delete the existing ones first.")
    if any(t.dimension != dimension or t.model_name != model_name for t in existing):
        raise BiometricError("Existing templates use a different model. Delete them first.")
    now = timezone.now()
    for vector in vectors:
        FaceTemplate.all_objects.create(
            school=user.school, user=user, embedding_enc=crypto.encrypt_vector(vector),
            dimension=dimension, model_name=model_name, consent_given_at=now,
            recorded_by=recorded_by,
        )
    return len(vectors)


def delete_templates(user):
    count, _ = FaceTemplate.all_objects.filter(user=user).delete()
    return count


# def kiosk_punch(device, probe):
#     """Identifies the person among the school's templates and records a punch."""
#     school = device.school
#     candidates, users = [], {}
#     rows = FaceTemplate.all_objects.filter(
#         school=school, is_active=True, user__is_active=True
#     ).select_related("user")
#     for template in rows:
#         try:
#             vector = crypto.decrypt_vector(template.embedding_enc)
#         except (InvalidToken, ValueError):
#             logger.error("Face template %s could not be decrypted", template.pk)
#             continue
#         candidates.append((template.user_id, vector))
#         users[template.user_id] = template.user
#     person_id, dist, reason = matching.identify(
#         probe, candidates, settings.FACE_MATCH_THRESHOLD, settings.FACE_MATCH_MARGIN
#     )
#     if person_id is None:
#         audit_log("KIOSK_NO_MATCH", school=school, object_type="RegisteredDevice",
#                   object_id=device.pk, message=f"Kiosk '{device.name}': no confident face match",
#                   metadata={"reason": reason, "distance": None if dist is None else round(dist, 4)})
#         return {"matched": False, "reason": reason}
#     user = users[person_id]
#     punch = attendance_services.record_device_punch(
#         user, device_ref=f"kiosk:{device.pk}", method=AttendancePunch.Method.FACE, score=dist
#     )
#     return {"matched": True, "user": user, "punch": punch}

def _prepare(embeddings, model_name):
    model_name = (model_name or "").strip()[:50]
    if not model_name:
        raise BiometricError("The model name is required.")
    if not isinstance(embeddings, list) or not 1 <= len(embeddings) <= MAX_TEMPLATES_PER_PERSON:
        raise BiometricError(f"Send 1 to {MAX_TEMPLATES_PER_PERSON} embeddings.")
    try:
        vectors = [matching.validate_vector(e) for e in embeddings]
    except ValueError:
        raise BiometricError("An embedding is invalid.")
    dimension = len(vectors[0])
    if any(len(v) != dimension for v in vectors):
        raise BiometricError("All embeddings must have the same length.")
    return model_name, vectors, dimension


@transaction.atomic
def enroll_student(*, student, embeddings, model_name, consent, consent_note, recorded_by):
    if consent is not True:
        raise BiometricError("The parent's or guardian's consent is required.")
    note = (consent_note or "").strip()[:200]
    if len(note) < 3:
        raise BiometricError("Record how the consent was given (for example the form number).")
    if student.school_id is None or student.status != Student.Status.ENROLLED:
        raise BiometricError("Only currently enrolled students can be enrolled.")
    model_name, vectors, dimension = _prepare(embeddings, model_name)
    existing = list(FaceTemplate.all_objects.filter(student=student, is_active=True))
    if len(existing) + len(vectors) > MAX_TEMPLATES_PER_PERSON:
        raise BiometricError("Too many templates. Delete the existing ones first.")
    if any(t.dimension != dimension or t.model_name != model_name for t in existing):
        raise BiometricError("Existing templates use a different model. Delete them first.")
    now = timezone.now()
    for vector in vectors:
        FaceTemplate.all_objects.create(
            school=student.school, student=student, embedding_enc=crypto.encrypt_vector(vector),
            dimension=dimension, model_name=model_name, consent_given_at=now, consent_note=note,
            recorded_by=recorded_by,
        )
    return len(vectors)


def delete_student_templates(student):
    count, _ = FaceTemplate.all_objects.filter(student=student).delete()
    return count


def notify_guardians(student, punch):
    """In-app notice to every guardian with a login. Never raises."""
    try:
        school = student.school
        local = punch.punched_at.astimezone(attendance_services.school_tz(school))
        entering = punch.punch_type == AttendancePunch.PunchType.IN
        title = f"{student.first_name} {'arrived at school' if entering else 'left school'}"[:150]
        body = (f"{student.full_name} was recorded {'entering' if entering else 'leaving'} the school "
                f"at {local:%H:%M} on {local:%d %b %Y}.")
        guardians = Guardian.all_objects.filter(
            school=school, student_links__student=student, user__isnull=False, user__is_active=True
        ).select_related("user").distinct()
        for guardian in guardians:
            Notification.all_objects.create(school=school, user=guardian.user, title=title, body=body)
    except Exception:
        logger.exception("Could not notify the guardians of student %s", student.pk)


def kiosk_punch(device, probe):
    """Identifies a staff member or student among the school's templates and records a punch."""
    school = device.school
    candidates, owners = [], {}
    rows = (
        FaceTemplate.all_objects.filter(school=school, is_active=True)
        .filter(Q(user__is_active=True) | Q(student__status=Student.Status.ENROLLED))
        .select_related("user", "student")
    )
    for template in rows:
        try:
            vector = crypto.decrypt_vector(template.embedding_enc)
        except (InvalidToken, ValueError):
            logger.error("Face template %s could not be decrypted", template.pk)
            continue
        key = ("u", template.user_id) if template.user_id else ("s", template.student_id)
        candidates.append((key, vector))
        owners[key] = template.user if template.user_id else template.student
    person, dist, reason = matching.identify(
        probe, candidates, settings.FACE_MATCH_THRESHOLD, settings.FACE_MATCH_MARGIN
    )
    if person is None:
        audit_log("KIOSK_NO_MATCH", school=school, object_type="RegisteredDevice",
                  object_id=device.pk, message=f"Kiosk '{device.name}': no confident face match",
                  metadata={"reason": reason, "distance": None if dist is None else round(dist, 4)})
        return {"matched": False, "reason": reason}
    owner = owners[person]
    if person[0] == "u":
        punch = attendance_services.record_device_punch(
            owner, device_ref=f"kiosk:{device.pk}", method=AttendancePunch.Method.FACE, score=dist)
        return {"matched": True, "kind": "staff", "user": owner, "punch": punch}
    punch = attendance_services.record_student_device_punch(
        owner, device_ref=f"kiosk:{device.pk}", method=AttendancePunch.Method.FACE, score=dist)
    if punch.status != AttendancePunch.Status.REJECTED:
        notify_guardians(owner, punch)
    return {"matched": True, "kind": "student", "student": owner, "punch": punch}