import hashlib
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import log as audit_log
from apps.hr.models import StaffProfile
from apps.students import services as student_services
from apps.tenants.models import School

from .models import License

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no 0, O, 1, I
PREFIX = "ERP"
GROUPS, GROUP_LEN = 5, 4
MAX_DAYS = 3650
MAX_COUNT = 200
BANNER_DAYS = 14


class LicenseError(Exception):
    pass


def normalize(raw):
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())


def _canonical(raw):
    value = normalize(raw)
    if len(value) == GROUPS * GROUP_LEN:
        value = PREFIX + value
    return value


def hash_key(raw):
    return hashlib.sha256(_canonical(raw).encode("utf-8")).hexdigest()


def _new_key():
    body = "".join(secrets.choice(ALPHABET) for _ in range(GROUPS * GROUP_LEN))
    return PREFIX + "-" + "-".join(body[i:i + GROUP_LEN] for i in range(0, len(body), GROUP_LEN))


def validate_fields(plan, duration_days, school=None, redeem_by=None):
    today = timezone.localdate()
    if plan is None or not plan.is_active:
        raise LicenseError("Choose an active plan.")
    if not isinstance(duration_days, int) or not 1 <= duration_days <= MAX_DAYS:
        raise LicenseError(f"Days must be between 1 and {MAX_DAYS}.")
    if school is not None and not school.is_active:
        raise LicenseError("That school is not active.")
    if redeem_by is not None and redeem_by < today:
        raise LicenseError("The 'redeem by' date is in the past.")


def issue_instance(lic, by=None):
    """Gives a new License object its key, saves it and returns the raw key (shown once)."""
    validate_fields(lic.plan, lic.duration_days, lic.school, lic.redeem_by)
    for _ in range(5):
        raw = _new_key()
        digest = hash_key(raw)
        if not License.objects.filter(key_hash=digest).exists():
            break
    else:
        raise LicenseError("Could not create a unique key. Try again.")
    lic.key_hash = digest
    lic.key_hint = normalize(raw)[-4:]
    lic.status = License.Status.UNUSED
    lic.created_by = by if by is not None and by.pk else None
    lic.save()
    audit_log("LICENSE_GENERATED", user=by, school=lic.school, object_type="License", object_id=lic.pk,
              message=f"License ...{lic.key_hint} generated ({lic.plan.name}, {lic.duration_days} days)")
    return raw


@transaction.atomic
def generate_licenses(*, plan, duration_days, count=1, school=None, redeem_by=None, note="", by=None):
    if not isinstance(count, int) or not 1 <= count <= MAX_COUNT:
        raise LicenseError(f"Create between 1 and {MAX_COUNT} keys at a time.")
    validate_fields(plan, duration_days, school, redeem_by)
    out = []
    for _ in range(count):
        lic = License(plan=plan, duration_days=duration_days, school=school, redeem_by=redeem_by,
                      note=(note or "").strip()[:255])
        out.append((lic, issue_instance(lic, by)))
    return out


@transaction.atomic
def revoke_license(lic, reason, by=None):
    lic = License.objects.select_for_update().get(pk=lic.pk)
    if lic.status != License.Status.UNUSED:
        raise LicenseError("Only unused licenses can be revoked.")
    lic.status = License.Status.REVOKED
    lic.revoked_at = timezone.now()
    lic.revoked_reason = (reason or "").strip()[:255] or "Revoked"
    lic.save(update_fields=["status", "revoked_at", "revoked_reason", "updated_at"])
    audit_log("LICENSE_REVOKED", user=by, school=lic.school, object_type="License", object_id=lic.pk,
              message=f"License ...{lic.key_hint} revoked")
    return lic


def _warnings(school):
    out = []
    students = student_services.active_student_count(school)
    staff = StaffProfile.all_objects.filter(school=school, is_active=True).count()
    if students > school.plan.max_students:
        out.append(f"The {school.plan.name} plan allows {school.plan.max_students} students, "
                   f"but you have {students}. You cannot admit more until you are within the limit.")
    if staff > school.plan.max_staff:
        out.append(f"The {school.plan.name} plan allows {school.plan.max_staff} staff, "
                   f"but you have {staff}.")
    return out


@transaction.atomic
def redeem(raw_key, school, user):
    school = School.objects.select_for_update().select_related("plan").get(pk=school.pk)
    value = _canonical(raw_key)
    if len(value) != len(PREFIX) + GROUPS * GROUP_LEN:
        raise LicenseError("This is not a valid license key. Check it and try again.")
    lic = (License.objects.select_for_update().select_related("plan")
           .filter(key_hash=hashlib.sha256(value.encode("utf-8")).hexdigest()).first())
    if lic is None:
        raise LicenseError("This license key was not recognised.")
    if lic.status == License.Status.REDEEMED:
        raise LicenseError("This license key has already been used.")
    if lic.status == License.Status.REVOKED:
        raise LicenseError("This license key was cancelled. Contact the platform owner.")
    today = timezone.localdate()
    if lic.redeem_by and lic.redeem_by < today:
        raise LicenseError(f"This license key could be redeemed only until {lic.redeem_by:%d %b %Y}.")
    if lic.school_id and lic.school_id != school.pk:
        raise LicenseError("This license key was issued for a different school.")
    if not school.is_active:
        raise LicenseError("This school is not active. Contact the platform owner.")
    if not lic.plan.is_active:
        raise LicenseError("The plan of this key is no longer offered. Contact the platform owner.")
    if school.subscription_end is None:
        raise LicenseError("This school has no subscription end date, so no license is needed. "
                           "Contact the platform owner if you expected one.")
    old_end = school.subscription_end
    if old_end >= today:
        start, new_end = old_end + timedelta(days=1), old_end + timedelta(days=lic.duration_days)
    else:
        start, new_end = today, today + timedelta(days=lic.duration_days - 1)
    previous_plan = school.plan
    school.plan = lic.plan
    school.subscription_end = new_end
    if old_end < today or school.subscription_start is None:
        school.subscription_start = start
    school.save(update_fields=["plan", "subscription_start", "subscription_end", "updated_at"])
    lic.status = License.Status.REDEEMED
    lic.redeemed_school, lic.redeemed_by, lic.redeemed_at = school, user, timezone.now()
    lic.period_start, lic.period_end = start, new_end
    lic.save(update_fields=["status", "redeemed_school", "redeemed_by", "redeemed_at",
                            "period_start", "period_end", "updated_at"])
    audit_log("LICENSE_REDEEMED", user=user, school=school, object_type="License", object_id=lic.pk,
              message=f"License ...{lic.key_hint} redeemed: {lic.plan.name} until {new_end}")
    return {"license": lic, "start": start, "end": new_end,
            "plan_changed": previous_plan.pk != lic.plan_id, "warnings": _warnings(school)}


def subscription_state(school, today=None):
    today = today or timezone.localdate()
    if not school.is_active:
        return {"state": "inactive", "days_left": None}
    if school.subscription_end is None:
        return {"state": "unlimited", "days_left": None}
    left = (school.subscription_end - today).days
    if left >= 0:
        return {"state": "active", "days_left": left}
    if -left <= settings.LICENSE_GRACE_DAYS:
        return {"state": "grace", "days_left": left}
    return {"state": "expired", "days_left": left}


def renewal_banner(school):
    info = subscription_state(school)
    left = info["days_left"]
    if info["state"] == "active" and left <= BANNER_DAYS:
        return "Your subscription ends today." if left == 0 else f"Your subscription ends in {left} day(s)."
    if info["state"] == "grace":
        stop = settings.LICENSE_GRACE_DAYS + left
        return (f"Your subscription expired {-left} day(s) ago. "
                + ("Access stops after the grace period." if settings.LICENSE_ENFORCEMENT else "") + f" ({stop} day(s) of grace left)")
    return ""


def stats():
    counts = {s: License.objects.filter(status=s).count() for s in License.Status.values}
    return counts


def renewals_due(days=30):
    today = timezone.localdate()
    schools = list(School.objects.filter(
        is_active=True, subscription_end__isnull=False,
        subscription_end__lte=today + timedelta(days=days)).select_related("plan").order_by("subscription_end"))
    for school in schools:
        school.days_left = (school.subscription_end - today).days
    return schools