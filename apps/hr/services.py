from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.attendance import services as attendance_services
from apps.tenants.models import AcademicSession
from .models import ZERO, Holiday, LeaveRequest, PayrollSettings, Payslip, SalaryRevision, StaffProfile

CENT = Decimal("0.01")
WEEKLY_OFF = 6  # Sunday (date.weekday())
MAX_LEAVE_SPAN_DAYS = 120
LR = LeaveRequest.Status
PS = Payslip.Status
HALF = Decimal("0.5")
ONE = Decimal("1")
RUPEE = Decimal("1")
EARNING_KEYS = ("basic_salary", "hra", "da", "ta", "allowances")
STRUCT_KEYS = EARNING_KEYS + ("deductions", "tds", "professional_tax")

class HRError(Exception):
    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def iter_dates(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def holiday_dates(school, start, end):
    return set(
        Holiday.all_objects.filter(school=school, date__gte=start, date__lte=end)
        .values_list("date", flat=True)
    )


# def is_working_day(day, holidays):
#     return day.weekday() != WEEKLY_OFF and day not in holidays


# def count_leave_days(school, start, end):
#     holidays = holiday_dates(school, start, end)
#     return sum(1 for d in iter_dates(start, end) if is_working_day(d, holidays))
def get_payroll_settings(school):
    obj, _ = PayrollSettings.objects.get_or_create(school=school)
    return obj


def weekly_offs(school):
    raw = PayrollSettings.objects.filter(school=school).values_list("weekly_off_days", flat=True).first()
    if raw is None:
        return (WEEKLY_OFF,)
    return tuple(sorted({int(p) for p in raw.split(",") if p.strip().isdigit() and 0 <= int(p) <= 6}))


def is_working_day(day, holidays, weekly_off=None):
    off = (WEEKLY_OFF,) if weekly_off is None else weekly_off
    return day.weekday() not in off and day not in holidays


def count_leave_days(school, start, end):
    holidays = holiday_dates(school, start, end)
    offs = weekly_offs(school)
    return sum(1 for d in iter_dates(start, end) if is_working_day(d, holidays, offs))

# ------------------------------------------------------------------ leave ---
def leave_period(school, day):
    session = AcademicSession.all_objects.filter(
        school=school, start_date__lte=day, end_date__gte=day
    ).first()
    if session is not None:
        return session.start_date, session.end_date
    return date(day.year, 1, 1), date(day.year, 12, 31)


def leave_remaining(user, leave_type, day, statuses, exclude_pk=None):
    """Days left in the period containing `day`, or None if the type is unlimited."""
    if leave_type.days_per_year == 0:
        return None
    start, end = leave_period(user.school, day)
    qs = LeaveRequest.all_objects.filter(
        user=user, leave_type=leave_type, status__in=statuses,
        start_date__gte=start, start_date__lte=end,
    )
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    used = qs.aggregate(s=Sum("days"))["s"] or 0
    return leave_type.days_per_year - used

@transaction.atomic
def apply_leave(*, user, leave_type, start_date, end_date, reason, half_day=False):
    school = user.school
    if school is None:
        raise HRError("Only school accounts can apply for leave.")
    if leave_type.school_id != school.pk:
        raise HRError("Invalid leave type.")
    reason = (reason or "").strip()
    if not reason:
        raise HRError("A reason is required.")
    if end_date < start_date:
        raise HRError("The end date cannot be before the start date.")
    if (end_date - start_date).days > MAX_LEAVE_SPAN_DAYS:
        raise HRError(f"A request can span at most {MAX_LEAVE_SPAN_DAYS} days.")
    if half_day:
        if start_date != end_date:
            raise HRError("A half-day request must be for a single date.")
        days = HALF if count_leave_days(school, start_date, end_date) else Decimal("0")
    else:
        days = Decimal(count_leave_days(school, start_date, end_date))
    if days == 0:
        raise HRError("The selected dates contain only holidays or weekly offs.")
    if LeaveRequest.all_objects.filter(
        user=user, status__in=[LR.PENDING, LR.APPROVED],
        start_date__lte=end_date, end_date__gte=start_date,
    ).exists():
        raise HRError("You already have a leave request for some of these dates.")
    remaining = leave_remaining(user, leave_type, start_date, [LR.PENDING, LR.APPROVED])
    if remaining is not None and days > remaining:
        raise HRError(f"Only {max(remaining, 0)} day(s) of {leave_type.name} are left.")
    return LeaveRequest.all_objects.create(
        school=school, user=user, leave_type=leave_type, start_date=start_date,
        end_date=end_date, days=days, is_half_day=bool(half_day), reason=reason[:255],
    )

@transaction.atomic
def decide_leave(leave_request, *, approve, by, note=""):
    req = (
        LeaveRequest.all_objects.select_for_update()
        .select_related("user", "leave_type").get(pk=leave_request.pk)
    )
    if req.status != LR.PENDING:
        raise HRError("This request was already decided.")
    if req.user_id == by.pk:
        raise HRError("You cannot decide your own leave request.")
    note = (note or "").strip()
    if approve:
        remaining = leave_remaining(req.user, req.leave_type, req.start_date, [LR.APPROVED], exclude_pk=req.pk)
        if remaining is not None and req.days > remaining:
            raise HRError(f"Only {max(remaining, 0)} day(s) of {req.leave_type.name} are left for this person.")
    elif not note:
        raise HRError("A reason is required to reject a request.")
    req.status = LR.APPROVED if approve else LR.REJECTED
    req.decided_by = by
    req.decided_at = timezone.now()
    req.decision_note = note[:255]
    req.save(update_fields=["status", "decided_by", "decided_at", "decision_note", "updated_at"])
    return req


@transaction.atomic
def cancel_leave(leave_request, *, user):
    req = LeaveRequest.all_objects.select_for_update().get(pk=leave_request.pk)
    if req.user_id != user.pk:
        raise HRError("You can only cancel your own requests.")
    if req.status != LR.PENDING:
        raise HRError("Only pending requests can be cancelled.")
    req.status = LR.CANCELLED
    req.save(update_fields=["status", "updated_at"])
    return req


# ---------------------------------------------------------------- payroll ---
def validate_month(school, year, month):
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HRError("Invalid month.")
    today = attendance_services.local_today(school)
    if (year, month) >= (today.year, today.month):
        raise HRError("Payroll can only be generated for a completed month.")


def _structure_items(profile, revisions):
    items = [(date.min, {k: getattr(profile, k) for k in STRUCT_KEYS})]
    for rev in revisions:
        items.append((rev.effective_from, {k: getattr(rev, k) for k in STRUCT_KEYS}))
    return items


def _structure_on(items, day):
    current = items[0][1]
    for start, values in items[1:]:
        if start <= day:
            current = values
        else:
            break
    return current


def salary_structure_on(user, day):
    profile = StaffProfile.all_objects.filter(user=user).first()
    if profile is None:
        return None
    revisions = list(SalaryRevision.all_objects.filter(user=user).order_by("effective_from", "id"))
    return _structure_on(_structure_items(profile, revisions), day)


@transaction.atomic
def generate_payslips(school, year, month):
    """Creates or refreshes DRAFT payslips. Returns (created, updated, skipped)."""
    validate_month(school, year, month)
    first = date(year, month, 1)
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    holidays = holiday_dates(school, first, last)
    offs = weekly_offs(school)
    base_days = [d for d in iter_dates(first, last) if is_working_day(d, holidays, offs)]

    profiles = [
        p for p in StaffProfile.all_objects.filter(
            school=school, joining_date__lte=last
        ).select_related("user")
        if (p.is_active and p.user.is_active) or (p.left_on is not None and p.left_on >= first)
    ]
    if not profiles:
        raise HRError("No active staff profiles for this month. Create staff profiles first.")
    user_ids = [p.user_id for p in profiles]
    pay_cfg = get_payroll_settings(school)

    tz = attendance_services.school_tz(school)
    cfg = attendance_services.get_settings(school)
    punches_by = {}
    tracked = [p.user_id for p in profiles if p.track_attendance]
    if tracked:
        window_start = attendance_services.day_bounds(school, first)[0]
        window_end = attendance_services.day_bounds(school, last)[1]
        for punch in attendance_services.valid_punches(school).filter(
            user_id__in=tracked, punched_at__gte=window_start, punched_at__lt=window_end
        ):
            local_day = punch.punched_at.astimezone(tz).date()
            punches_by.setdefault((punch.user_id, local_day), []).append(punch)

    paid_leave, unpaid_leave = {}, {}
    for lr in LeaveRequest.all_objects.filter(
        school=school, user_id__in=user_ids, status=LR.APPROVED,
        start_date__lte=last, end_date__gte=first,
    ).select_related("leave_type"):
        bucket = (paid_leave if lr.leave_type.is_paid else unpaid_leave).setdefault(lr.user_id, {})
        fraction = HALF if lr.is_half_day else ONE
        for d in iter_dates(max(lr.start_date, first), min(lr.end_date, last)):
            bucket[d] = fraction

    revisions = {}
    for rev in SalaryRevision.all_objects.filter(
        school=school, user_id__in=user_ids
    ).order_by("effective_from", "id"):
        revisions.setdefault(rev.user_id, []).append(rev)

    existing = {s.user_id: s for s in Payslip.all_objects.filter(school=school, year=year, month=month)}
    created = updated = skipped = 0
    for profile in profiles:
        slip = existing.get(profile.user_id)
        if slip is not None and slip.status != PS.DRAFT:
            skipped += 1
            continue
        working = [
            d for d in base_days
            if d >= profile.joining_date and (profile.left_on is None or d <= profile.left_on)
        ]
        if not working:
            continue
        items = _structure_items(profile, revisions.get(profile.user_id, []))
        on_paid = paid_leave.get(profile.user_id, {})
        on_unpaid = unpaid_leave.get(profile.user_id, {})
        credit_total = Decimal("0")
        incomplete = 0
        totals = {k: ZERO for k in STRUCT_KEYS}
        lost = {k: ZERO for k in STRUCT_KEYS}
        for d in working:
            paid_part = on_paid.get(d, Decimal("0"))
            rest = max(ONE - paid_part - on_unpaid.get(d, Decimal("0")), Decimal("0"))
            day_credit = paid_part
            if rest > 0:
                if not profile.track_attendance:
                    day_credit += rest
                else:
                    status = attendance_services.summarize(
                        punches_by.get((profile.user_id, d), []), cfg, tz
                    )["status"]
                    if status == "present":
                        day_credit += rest
                    elif status == "half_day":
                        # on a half-day leave the other half was worked; otherwise it is a short day
                        day_credit += rest if rest < ONE else rest * HALF
                    elif status == "incomplete":
                        incomplete += 1
            credit_total += day_credit
            structure = _structure_on(items, d)
            for key in STRUCT_KEYS:
                totals[key] += structure[key]
                lost[key] += (ONE - day_credit) * structure[key]

        wd = len(working)
        comp = {k: (totals[k] / wd).quantize(CENT, rounding=ROUND_HALF_UP) for k in STRUCT_KEYS}
        gross = sum((comp[k] for k in EARNING_KEYS), ZERO)
        lop_days = Decimal(wd) - credit_total
        lop_deduction = (sum(lost[k] for k in EARNING_KEYS) / wd).quantize(CENT, rounding=ROUND_HALF_UP)

        pf_emp = pf_er = ZERO
        if profile.pf_applicable:
            lost_wage = ((lost["basic_salary"] + lost["da"]) / wd).quantize(CENT, rounding=ROUND_HALF_UP)
            wage = max(comp["basic_salary"] + comp["da"] - lost_wage, ZERO)
            if pay_cfg.pf_use_ceiling:
                wage = min(wage, pay_cfg.pf_wage_ceiling)
            pf_emp = (wage * pay_cfg.pf_rate / 100).quantize(RUPEE, rounding=ROUND_HALF_UP)
            pf_er = (wage * pay_cfg.employer_pf_rate / 100).quantize(RUPEE, rounding=ROUND_HALF_UP)
        esi_emp = esi_er = ZERO
        if profile.esi_applicable and ZERO < gross <= pay_cfg.esi_wage_ceiling:
            earned = max(gross - lop_deduction, ZERO)
            esi_emp = (earned * pay_cfg.esi_rate / 100).quantize(RUPEE, rounding=ROUND_CEILING)
            esi_er = (earned * pay_cfg.employer_esi_rate / 100).quantize(RUPEE, rounding=ROUND_CEILING)

        fixed = comp["deductions"] + comp["tds"] + comp["professional_tax"]
        net = max(gross - lop_deduction - fixed - pf_emp - esi_emp, ZERO)
        values = dict(
            working_days=wd, paid_days=credit_total, lop_days=lop_days, incomplete_days=incomplete,
            basic=comp["basic_salary"], hra=comp["hra"], da=comp["da"], ta=comp["ta"],
            allowances=comp["allowances"], deductions=comp["deductions"], tds=comp["tds"],
            professional_tax=comp["professional_tax"], lop_deduction=lop_deduction,
            pf_employee=pf_emp, esi_employee=esi_emp, employer_pf=pf_er, employer_esi=esi_er,
            net_pay=net,
        )
        if slip is None:
            Payslip.all_objects.create(
                school=school, user=profile.user, year=year, month=month, **values
            )
            created += 1
        else:
            for key, value in values.items():
                setattr(slip, key, value)
            slip.save()
            updated += 1
    return created, updated, skipped

@transaction.atomic
def finalize_payslips(school, year, month):
    drafts = list(
        Payslip.all_objects.select_for_update().filter(
            school=school, year=year, month=month, status=PS.DRAFT
        )
    )
    if not drafts:
        raise HRError("There are no draft payslips for this month.")
    now = timezone.now()
    for slip in drafts:
        slip.status = PS.FINAL
        slip.finalized_at = now
        slip.save()
    return len(drafts)


@transaction.atomic
def mark_paid(payslip, *, paid_on, reference=""):
    slip = Payslip.all_objects.select_for_update().select_related("school").get(pk=payslip.pk)
    if slip.status != PS.FINAL:
        raise HRError("Only finalized payslips can be marked as paid.")
    today = attendance_services.local_today(slip.school)
    paid_on = paid_on or today
    if paid_on > today:
        raise HRError("The payment date cannot be in the future.")
    slip.status = PS.PAID
    slip.paid_on = paid_on
    slip.payment_ref = (reference or "")[:100]
    slip.save(update_fields=["status", "paid_on", "payment_ref", "updated_at"])
    return slip

SEPARATION_STATUSES = {"resigned", "terminated", "retired", "contract_ended"}


def check_staff_capacity(school):
    limit = school.plan.max_staff
    if StaffProfile.all_objects.filter(school=school, is_active=True).count() >= limit:
        raise HRError(f"Staff limit of {limit} reached for your plan.")


@transaction.atomic
def separate_staff(profile, *, status, left_on, reason, by):
    profile = (
        StaffProfile.all_objects.select_for_update().select_related("user", "school").get(pk=profile.pk)
    )
    if status not in SEPARATION_STATUSES:
        raise HRError("Invalid status.")
    if profile.user_id == by.pk:
        raise HRError("You cannot separate your own account.")
    if not profile.is_active:
        raise HRError("This person is already separated.")
    reason = (reason or "").strip()
    if not reason:
        raise HRError("A reason is required.")
    if left_on > attendance_services.local_today(profile.school):
        raise HRError("The last working day cannot be in the future.")
    if left_on < profile.joining_date:
        raise HRError("The last working day cannot be before the joining date.")
    profile.employment_status = status
    profile.left_on = left_on
    profile.left_reason = reason[:255]
    profile.is_active = False
    profile.save()
    user = profile.user
    user.is_active = False
    user.save(update_fields=["is_active"])
    LeaveRequest.all_objects.filter(user=user, status=LR.PENDING).update(status=LR.CANCELLED)
    return profile


@transaction.atomic
def reinstate_staff(profile):
    profile = (
        StaffProfile.all_objects.select_for_update().select_related("user", "school").get(pk=profile.pk)
    )
    if profile.is_active:
        raise HRError("This person is already employed.")
    check_staff_capacity(profile.school)
    profile.employment_status = StaffProfile.EmploymentStatus.ACTIVE
    profile.left_on = None
    profile.left_reason = ""
    profile.is_active = True
    profile.save()
    user = profile.user
    user.is_active = True
    user.save(update_fields=["is_active"])
    return profile


def apply_secrets(personal, *, aadhaar="", pan="", account="", clear=()):
    from apps.core import fieldcrypto

    for kind, value, enc_field, last_field in (
        ("aadhaar", aadhaar, "aadhaar_enc", "aadhaar_last4"),
        ("pan", pan, "pan_enc", "pan_last4"),
        ("account", account, "bank_account_enc", "bank_account_last4"),
    ):
        if value:
            setattr(personal, enc_field, fieldcrypto.encrypt_text(value))
            setattr(personal, last_field, value[-4:])
        elif kind in clear:
            setattr(personal, enc_field, "")
            setattr(personal, last_field, "")