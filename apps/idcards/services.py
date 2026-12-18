import base64
import io
import re
import secrets
from datetime import timedelta
from .models import CardDesign, IDCard
from types import SimpleNamespace
import qrcode
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance_services
from apps.hr.models import StaffPersonal, StaffProfile
from apps.students.models import Enrollment, Student, StudentGuardian

from .models import IDCard

Kind = IDCard.Kind
VALID_DAYS = 365
MAX_PRINT = 100
MAX_BULK = 500
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
STATUS_LABELS = {"valid": "Valid", "expired": "Expired", "revoked": "Revoked", "none": "No card"}


class CardError(Exception):
    pass


def local_today(school):
    return attendance_services.local_today(school)


def age_on(dob, today):
    if dob is None:
        return None
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def accent_color(school):
    return school.primary_color if _HEX.match(school.primary_color or "") else "#1d4ed8"


# ------------------------------------------------------------------- urls ---
def public_base(request):
    base = getattr(settings, "PUBLIC_BASE_URL", "")
    if base:
        return base.rstrip("/")
    return request.build_absolute_uri("/").rstrip("/")


def verify_url(request, token):
    return public_base(request) + reverse("idcards:verify", args=[token])


def qr_data_uri(url):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ----------------------------------------------------------------- people ---
def student_people(school, *, class_id=None, q=""):
    qs = Student.all_objects.filter(school=school, status=Student.Status.ENROLLED)
    if q:
        qs = qs.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(admission_no__icontains=q)
        )
    if class_id:
        session = school.current_session
        if session is None:
            return qs.none()
        qs = qs.filter(enrollments__session=session, enrollments__school_class_id=class_id)
    return qs.distinct().order_by("first_name", "last_name", "pk")


def staff_people(school, *, q=""):
    qs = StaffProfile.all_objects.filter(
        school=school, is_active=True, user__is_active=True
    ).select_related("user", "user__role")
    if q:
        qs = qs.filter(
            Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q)
            | Q(user__username__icontains=q) | Q(employee_code__icontains=q)
        )
    return qs.order_by("user__first_name", "user__username", "pk")


def latest_cards(school, kind, ids):
    field = "student_id__in" if kind == Kind.STUDENT else "user_id__in"
    out = {}
    for card in IDCard.all_objects.filter(school=school, kind=kind, **{field: list(ids)}).order_by("id"):
        out[card.student_id if kind == Kind.STUDENT else card.user_id] = card
    return out


def class_labels(school, student_ids):
    session = school.current_session
    if session is None or not student_ids:
        return {}
    return {
        e.student_id: f"{e.school_class.name}-{e.section.name}"
        for e in Enrollment.all_objects.filter(
            school=school, session=session, student_id__in=list(student_ids)
        ).select_related("school_class", "section")
    }


def list_rows(school, kind, people):
    today = local_today(school)
    rows = []
    if kind == Kind.STUDENT:
        latest = latest_cards(school, kind, [p.pk for p in people])
        labels = class_labels(school, [p.pk for p in people])
        for p in people:
            card = latest.get(p.pk)
            status = card.status_on(today) if card else "none"
            rows.append({
                "id": p.pk, "name": p.full_name,
                "detail": f"{labels.get(p.pk, '-')} · {p.admission_no}",
                "card": card, "status": status, "status_label": STATUS_LABELS[status],
            })
    else:
        latest = latest_cards(school, kind, [p.user_id for p in people])
        for p in people:
            card = latest.get(p.user_id)
            status = card.status_on(today) if card else "none"
            rows.append({
                "id": p.user_id, "name": p.user.get_full_name() or p.user.username,
                "detail": f"{p.employee_code} · {p.designation or p.department or ''}",
                "card": card, "status": status, "status_label": STATUS_LABELS[status],
            })
    return rows


# -------------------------------------------------------------- lifecycle ---
def issue_card(*, school, kind, person, by):
    """person: a Student (kind=student) or a StaffProfile (kind=staff)."""
    if kind not in Kind.values:
        raise CardError("Invalid card type.")
    today = local_today(school)
    with transaction.atomic():
        if kind == Kind.STUDENT:
            student = Student.all_objects.filter(pk=person.pk, school=school).first()
            if student is None:
                raise CardError("This student does not belong to this school.")
            if student.status != Student.Status.ENROLLED:
                raise CardError("Only enrolled students can get a card.")
            fields = {"student": student}
        else:
            profile = StaffProfile.all_objects.select_related("user").filter(
                pk=person.pk, school=school).first()
            if profile is None:
                raise CardError("This staff member does not belong to this school.")
            if not (profile.is_active and profile.user.is_active):
                raise CardError("Only currently employed staff can get a card.")
            fields = {"user": profile.user}
        open_cards = list(
            IDCard.all_objects.select_for_update().filter(
                school=school, kind=kind, revoked_at__isnull=True, **fields)
        )
        for card in open_cards:
            if card.status_on(today) == "valid":
                raise CardError("This person already has a valid card. Revoke or reissue it.")
        now = timezone.now()
        for card in open_cards:  # only expired cards remain here
            card.revoked_at = now
            card.revoked_reason = "Renewed after expiry"
            card.save(update_fields=["revoked_at", "revoked_reason", "updated_at"])
        return IDCard.all_objects.create(
            school=school, kind=kind, token=secrets.token_urlsafe(32), issued_on=today,
            valid_until=today + timedelta(days=VALID_DAYS), issued_by=by, **fields,
        )


def revoke_card(card, *, reason):
    reason = (reason or "").strip()
    with transaction.atomic():
        card = IDCard.all_objects.select_for_update().get(pk=card.pk)
        if card.revoked_at is not None:
            raise CardError("This card is already revoked.")
        if not reason:
            raise CardError("A reason is required.")
        card.revoked_at = timezone.now()
        card.revoked_reason = reason[:255]
        card.save(update_fields=["revoked_at", "revoked_reason", "updated_at"])
        return card


def reissue_card(card, *, reason, by):
    """Revokes the card and issues a new one. Both happen or neither does."""
    reason = (reason or "").strip() or "Reissued"
    with transaction.atomic():
        old = revoke_card(card, reason=reason)
        if old.kind == Kind.STUDENT:
            person = old.student
        else:
            person = StaffProfile.all_objects.filter(user_id=old.user_id).first()
            if person is None:
                raise CardError("This person has no staff profile.")
        return issue_card(school=old.school, kind=old.kind, person=person, by=by)


def issue_missing(*, school, kind, class_id=None, by):
    if kind == Kind.STUDENT:
        people = list(student_people(school, class_id=class_id))
        key = lambda p: p.pk
    else:
        people = list(staff_people(school))
        key = lambda p: p.user_id
    latest = latest_cards(school, kind, [key(p) for p in people])
    today = local_today(school)
    todo, already = [], 0
    for p in people:
        card = latest.get(key(p))
        if card is not None and card.status_on(today) == "valid":
            already += 1
        else:
            todo.append(p)
    created = 0
    for p in todo[:MAX_BULK]:
        try:
            issue_card(school=school, kind=kind, person=p, by=by)
        except CardError:
            continue
        created += 1
    return {"created": created, "already": already, "remaining": max(0, len(todo) - MAX_BULK)}


# ------------------------------------------------------------------ cards ---
def person_active(card):
    if card.kind == Kind.STUDENT:
        return card.student.status == Student.Status.ENROLLED
    profile = StaffProfile.all_objects.filter(user_id=card.user_id).first()
    return bool(profile and profile.is_active and card.user.is_active)


def verification_state(card):
    state = card.status_on(local_today(card.school))
    if state == "valid" and not person_active(card):
        return "inactive"
    return state


def card_photo(card):
    if card.kind == Kind.STUDENT:
        return card.student.photo
    profile = StaffProfile.all_objects.filter(user_id=card.user_id).first()
    return profile.photo if profile else None


def public_details(card):
    """What the public verification page may show. No phones, addresses or ID numbers."""
    school = card.school
    if card.kind == Kind.STUDENT:
        student = card.student
        session = school.current_session
        enrollment = None
        if session is not None:
            enrollment = Enrollment.all_objects.filter(
                school=school, student=student, session=session
            ).select_related("school_class", "section").first()
        line = f"{enrollment.school_class.name}-{enrollment.section.name} · {session.name}" if enrollment else ""
        return {"name": student.full_name, "kind_label": "Student", "line": line,
                "photo": bool(student.photo)}
    profile = StaffProfile.all_objects.filter(user_id=card.user_id).first()
    user = card.user
    line = ", ".join(x for x in [profile.designation if profile else "", profile.department if profile else ""] if x)
    if not line and user.role:
        line = user.role.name
    return {"name": user.get_full_name() or user.username, "kind_label": "Staff", "line": line,
            "photo": bool(profile and profile.photo)}


# def build_cards(school, cards, base):
#     """Data for printing. `base` is the public base URL without a trailing slash."""
#     today = local_today(school)
#     session = school.current_session
#     student_ids = [c.student_id for c in cards if c.kind == Kind.STUDENT]
#     user_ids = [c.user_id for c in cards if c.kind == Kind.STAFF]

#     enrollments = {}
#     if session is not None and student_ids:
#         for e in Enrollment.all_objects.filter(
#                 school=school, session=session, student_id__in=student_ids
#         ).select_related("school_class", "section"):
#             enrollments[e.student_id] = e
#     guardians = {}
#     if student_ids:
#         for link in StudentGuardian.all_objects.filter(
#                 school=school, student_id__in=student_ids
#         ).select_related("guardian").order_by("-is_primary", "id"):
#             guardians.setdefault(link.student_id, []).append(link.guardian)
#     profiles = {
#         p.user_id: p for p in StaffProfile.all_objects.filter(
#             school=school, user_id__in=user_ids).select_related("user", "user__role")
#     }
#     personals = {
#         p.profile_id: p for p in StaffPersonal.all_objects.filter(
#             school=school, profile__user_id__in=user_ids)
#     }

#     out = []
#     for card in cards:
#         qr = qr_data_uri(base + reverse("idcards:verify", args=[card.token]))
#         if card.kind == Kind.STUDENT:
#             s = card.student
#             e = enrollments.get(s.pk)
#             people = guardians.get(s.pk, [])
#             phone = people[0].phone if people else ""
#             emergency = ""
#             if len(people) > 1 and people[1].phone != phone:
#                 emergency = people[1].phone
#             klass = f"{e.school_class.name}-{e.section.name}" if e else "-"
#             if session is not None and e:
#                 klass += f" · {session.name}"
#             age = age_on(s.date_of_birth, today)
#             rows = [
#                 ("Class", klass), ("Adm. no", s.admission_no),
#                 ("Gender / Age", f"{s.get_gender_display()} / {age if age is not None else '-'}"),
#                 ("Blood group", s.blood_group or "-"),
#                 ("Phone", phone or "-"), ("Emergency", emergency or "-"),
#             ]
#             title, role_label, has_photo = s.full_name, "STUDENT", bool(s.photo)
#         else:
#             profile = profiles.get(card.user_id)
#             user = card.user
#             personal = personals.get(profile.pk) if profile else None
#             gender = personal.get_gender_display() if personal and personal.gender else "-"
#             age = age_on(personal.date_of_birth, today) if personal else None
#             phone = user.phone or (personal.personal_phone if personal else "")
#             emergency = personal.emergency_phone if personal else ""
#             rows = [
#                 ("Emp. code", profile.employee_code if profile else "-"),
#                 ("Department", (profile.department if profile else "") or "-"),
#                 ("Joined", profile.joining_date.strftime("%d-%m-%Y") if profile else "-"),
#                 ("Gender / Age", f"{gender} / {age if age is not None else '-'}"),
#                 ("Phone", phone or "-"), ("Emergency", emergency or "-"),
#             ]
#             title = user.get_full_name() or user.username
#             role_label = (profile.designation if profile else "") or (user.role.name if user.role else "STAFF")
#             has_photo = bool(profile and profile.photo)
#         out.append({
#             "card": card, "title": title, "role_label": role_label, "rows": rows,
#             "photo": has_photo, "qr": qr, "status": card.status_on(today),
#         })
#     return out

STUDENT_FIELDS = [
    ("class", "Class and session"), ("adm_no", "Admission number"), ("gender_age", "Gender and age"),
    ("dob", "Date of birth"), ("blood_group", "Blood group"), ("guardian", "Parent or guardian name"),
    ("phone", "Phone"), ("emergency", "Emergency number")]
STAFF_FIELDS = [
    ("emp_code", "Employee code"), ("department", "Department"), ("joined", "Joining date"),
    ("gender_age", "Gender and age"), ("dob", "Date of birth"), ("phone", "Phone"),
    ("emergency", "Emergency number")]
ROW_LABELS = {
    "class": "Class", "adm_no": "Adm. no", "gender_age": "Gender / Age", "dob": "Date of birth",
    "blood_group": "Blood group", "guardian": "Parent", "phone": "Phone", "emergency": "Emergency",
    "emp_code": "Emp. code", "department": "Department", "joined": "Joined"}
FONT_PT = {"small": "6", "normal": "6.5", "large": "7.5"}
MAX_FIELDS = 7
SAMPLE_STUDENT = {
    "class": "Class 5-A · 2026-27", "adm_no": "ADM00123", "gender_age": "Female / 10", "dob": "14-03-2016",
    "blood_group": "B+", "guardian": "Rajesh Sharma", "phone": "9876543210", "emergency": "9876500000"}
SAMPLE_STAFF = {
    "emp_code": "E100", "department": "Science", "joined": "01-04-2022", "gender_age": "Female / 34",
    "dob": "02-08-1992", "phone": "9876543211", "emergency": "9876500001"}


def get_design(school):
    return CardDesign.objects.get_or_create(school=school)[0]


def chosen(raw, catalog):
    """The selected keys, always in the catalog's order. Unknown keys are ignored."""
    picked = {part.strip() for part in (raw or "").split(",")}
    return [key for key, _label in catalog if key in picked]


def _date(value):
    return value.strftime("%d-%m-%Y") if value else "-"


def build_cards(school, cards, base, design=None):
    """Data for printing. `base` is the public base URL without a trailing slash."""
    design = design or get_design(school)
    student_keys = chosen(design.student_fields, STUDENT_FIELDS)
    staff_keys = chosen(design.staff_fields, STAFF_FIELDS)
    today = local_today(school)
    session = school.current_session
    student_ids = [c.student_id for c in cards if c.kind == Kind.STUDENT]
    user_ids = [c.user_id for c in cards if c.kind == Kind.STAFF]

    enrollments = {}
    if session is not None and student_ids:
        for e in Enrollment.all_objects.filter(
                school=school, session=session, student_id__in=student_ids
        ).select_related("school_class", "section"):
            enrollments[e.student_id] = e
    guardians = {}
    if student_ids:
        for link in StudentGuardian.all_objects.filter(
                school=school, student_id__in=student_ids
        ).select_related("guardian").order_by("-is_primary", "id"):
            guardians.setdefault(link.student_id, []).append(link.guardian)
    profiles = {
        p.user_id: p for p in StaffProfile.all_objects.filter(
            school=school, user_id__in=user_ids).select_related("user", "user__role")
    }
    personals = {
        p.profile_id: p for p in StaffPersonal.all_objects.filter(
            school=school, profile__user_id__in=user_ids)
    }

    out = []
    for card in cards:
        qr = qr_data_uri(base + reverse("idcards:verify", args=[card.token]))
        if card.kind == Kind.STUDENT:
            s = card.student
            e = enrollments.get(s.pk)
            people = guardians.get(s.pk, [])
            phone = people[0].phone if people else ""
            emergency = ""
            if len(people) > 1 and people[1].phone != phone:
                emergency = people[1].phone
            klass = f"{e.school_class.name}-{e.section.name}" if e else "-"
            if session is not None and e:
                klass += f" · {session.name}"
            age = age_on(s.date_of_birth, today)
            values = {
                "class": klass, "adm_no": s.admission_no,
                "gender_age": f"{s.get_gender_display()} / {age if age is not None else '-'}",
                "dob": _date(s.date_of_birth), "blood_group": s.blood_group or "-",
                "guardian": people[0].name if people else "-",
                "phone": phone or "-", "emergency": emergency or "-",
            }
            rows = [(ROW_LABELS[k], values[k]) for k in student_keys]
            title, role_label, has_photo = s.full_name, "STUDENT", bool(s.photo)
        else:
            profile = profiles.get(card.user_id)
            user = card.user
            personal = personals.get(profile.pk) if profile else None
            gender = personal.get_gender_display() if personal and personal.gender else "-"
            age = age_on(personal.date_of_birth, today) if personal else None
            phone = user.phone or (personal.personal_phone if personal else "")
            emergency = personal.emergency_phone if personal else ""
            values = {
                "emp_code": profile.employee_code if profile else "-",
                "department": (profile.department if profile else "") or "-",
                "joined": profile.joining_date.strftime("%d-%m-%Y") if profile else "-",
                "gender_age": f"{gender} / {age if age is not None else '-'}",
                "dob": _date(personal.date_of_birth if personal else None),
                "phone": phone or "-", "emergency": emergency or "-",
            }
            rows = [(ROW_LABELS[k], values[k]) for k in staff_keys]
            title = user.get_full_name() or user.username
            role_label = (profile.designation if profile else "") or (user.role.name if user.role else "STAFF")
            has_photo = bool(profile and profile.photo)
        out.append({
            "card": card, "title": title, "role_label": role_label, "rows": rows,
            "photo": has_photo, "qr": qr, "status": card.status_on(today),
        })
    return out


def sample_cards(school, design, base):
    """Two sample cards (student, staff) that follow the saved design. Nothing is stored."""
    today = local_today(school)
    qr = qr_data_uri(base + "/idcards/preview/")

    def make(title, role, keys, values):
        card = SimpleNamespace(pk=0, card_no="C000000", issued_on=today,
                               valid_until=today + timedelta(days=VALID_DAYS))
        return {"card": card, "title": title, "role_label": role,
                "rows": [(ROW_LABELS[k], values[k]) for k in keys],
                "photo": False, "qr": qr, "status": "valid"}

    return [
        make("Sample Student", "STUDENT", chosen(design.student_fields, STUDENT_FIELDS), SAMPLE_STUDENT),
        make("Sample Staff", "TEACHER", chosen(design.staff_fields, STAFF_FIELDS), SAMPLE_STAFF),
    ]