from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from apps.attendance import services as attendance_services
from apps.fees import services as fee_services
from apps.hr.models import StaffProfile
from apps.students.models import Student

from .models import ZERO, Book, BookCopy, LibrarySettings, Loan

CENT = Decimal("0.01")
MAX_COPIES_PER_ADD = 50
MAX_LOST_COST = Decimal("100000")
Copy = BookCopy.Status
Fine = Loan.FineStatus


class LibraryError(Exception):
    pass


def local_today(school):
    return attendance_services.local_today(school)


def get_settings(school):
    obj, _ = LibrarySettings.objects.get_or_create(school=school)
    return obj


def add_copies(book, count):
    if not 1 <= count <= MAX_COPIES_PER_ADD:
        raise LibraryError(f"Add between 1 and {MAX_COPIES_PER_ADD} copies at a time.")
    created = []
    with transaction.atomic():
        for _ in range(count):
            number = fee_services.next_number(book.school, "accession")
            created.append(BookCopy.all_objects.create(
                school=book.school, book=book, accession_no=f"ACC{number:06d}"))
    return created


def set_copy_status(copy, action):
    with transaction.atomic():
        copy = BookCopy.all_objects.select_for_update().get(pk=copy.pk)
        if action == "withdraw":
            if copy.status != Copy.AVAILABLE:
                raise LibraryError("Only an available copy can be withdrawn.")
            copy.status = Copy.WITHDRAWN
        elif action == "restore":
            if copy.status not in (Copy.WITHDRAWN, Copy.LOST):
                raise LibraryError("Only a withdrawn or lost copy can be restored.")
            copy.status = Copy.AVAILABLE
        else:
            raise LibraryError("Invalid action.")
        copy.save(update_fields=["status", "updated_at"])
        return copy


# --------------------------------------------------------------- borrowers ---
def find_borrower(school, kind, ident):
    ident = (ident or "").strip()
    if not ident:
        raise LibraryError("Enter the borrower's admission number, employee code or username.")
    if kind == "student":
        student = Student.all_objects.filter(school=school, admission_no__iexact=ident).first()
        if student is None:
            raise LibraryError("No student has this admission number.")
        if student.status != Student.Status.ENROLLED:
            raise LibraryError("This student is not currently enrolled.")
        return student
    if kind == "staff":
        profile = StaffProfile.all_objects.select_related("user").filter(
            school=school, employee_code__iexact=ident).first()
        staff = attendance_services.staff_queryset(school)
        user = profile.user if profile else staff.filter(username__iexact=ident).first()
        if user is None or not staff.filter(pk=user.pk).exists():
            raise LibraryError("No staff member matches this employee code or username.")
        if profile is not None and not profile.is_active:
            raise LibraryError("This staff member is no longer employed.")
        return user
    raise LibraryError("Choose student or staff.")


def _borrower_filter(borrower):
    return {"student": borrower} if isinstance(borrower, Student) else {"user": borrower}


# ------------------------------------------------------------- circulation ---
def _lock_copy(school, accession_no):
    copy = BookCopy.all_objects.select_for_update().filter(
        school=school, accession_no__iexact=(accession_no or "").strip()).first()
    if copy is None:
        raise LibraryError("No book copy has this accession number.")
    return copy


@transaction.atomic
def issue_book(*, school, accession_no, kind, ident, by):
    copy = _lock_copy(school, accession_no)
    if not copy.book.is_active:
        raise LibraryError("This book is not in circulation.")
    if copy.status != Copy.AVAILABLE:
        raise LibraryError(f"This copy is not available ({copy.get_status_display().lower()}).")
    borrower = find_borrower(school, kind, ident)
    cfg, today = get_settings(school), local_today(school)
    is_student = isinstance(borrower, Student)
    limit = cfg.student_max_books if is_student else cfg.staff_max_books
    days = cfg.student_loan_days if is_student else cfg.staff_loan_days
    mine = Loan.all_objects.filter(school=school, **_borrower_filter(borrower))
    open_loans = mine.filter(closed_on__isnull=True)
    if open_loans.count() >= limit:
        raise LibraryError(f"The limit of {limit} book(s) at a time is reached.")
    if open_loans.filter(due_date__lt=today).exists():
        raise LibraryError("This borrower has an overdue book. Return it first.")
    if mine.filter(fine_status=Fine.DUE).exists():
        raise LibraryError("This borrower has an unpaid library fine.")
    loan = Loan.all_objects.create(
        school=school, copy=copy, issued_on=today, due_date=today + timedelta(days=days),
        issued_by=by, **_borrower_filter(borrower))
    copy.status = Copy.ISSUED
    copy.save(update_fields=["status", "updated_at"])
    return loan


@transaction.atomic
def return_book(*, school, accession_no, by):
    copy = _lock_copy(school, accession_no)
    loan = Loan.all_objects.select_for_update().filter(copy=copy, closed_on__isnull=True).first()
    if loan is None:
        raise LibraryError("This copy is not currently issued.")
    cfg, today = get_settings(school), local_today(school)
    late = max(0, (today - loan.due_date).days)
    fine = (cfg.fine_per_day * late).quantize(CENT, rounding=ROUND_HALF_UP)
    loan.closed_on = today
    loan.outcome = Loan.Outcome.RETURNED
    loan.fine_amount = fine
    loan.fine_status = Fine.DUE if fine > 0 else Fine.NONE
    loan.save(update_fields=["closed_on", "outcome", "fine_amount", "fine_status", "updated_at"])
    copy.status = Copy.AVAILABLE
    copy.save(update_fields=["status", "updated_at"])
    return loan


@transaction.atomic
def renew_loan(loan):
    loan = Loan.all_objects.select_for_update().select_related("school").get(pk=loan.pk)
    if not loan.is_open:
        raise LibraryError("This loan is already closed.")
    cfg, today = get_settings(loan.school), local_today(loan.school)
    if loan.due_date < today:
        raise LibraryError("An overdue book cannot be renewed. Return it instead.")
    if loan.renewals >= cfg.max_renewals:
        raise LibraryError(f"This loan was already renewed the maximum {cfg.max_renewals} time(s).")
    days = cfg.student_loan_days if loan.student_id else cfg.staff_loan_days
    loan.due_date = loan.due_date + timedelta(days=days)
    loan.renewals += 1
    loan.save(update_fields=["due_date", "renewals", "updated_at"])
    return loan


@transaction.atomic
def mark_lost(loan, *, cost, note=""):
    loan = Loan.all_objects.select_for_update().select_related("school").get(pk=loan.pk)
    if not loan.is_open:
        raise LibraryError("This loan is already closed.")
    try:
        cost = Decimal(str(cost).strip()).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise LibraryError("Enter the replacement cost as a number.")
    if not cost.is_finite() or cost < 0 or cost > MAX_LOST_COST:
        raise LibraryError("The replacement cost is out of range.")
    loan.closed_on = local_today(loan.school)
    loan.outcome = Loan.Outcome.LOST
    loan.fine_amount = cost
    loan.fine_status = Fine.DUE if cost > 0 else Fine.NONE
    loan.fine_note = (note or "")[:255]
    loan.save(update_fields=["closed_on", "outcome", "fine_amount", "fine_status",
                             "fine_note", "updated_at"])
    BookCopy.all_objects.filter(pk=loan.copy_id).update(status=Copy.LOST)
    return loan


@transaction.atomic
def settle_fine(loan, *, action, note=""):
    loan = Loan.all_objects.select_for_update().get(pk=loan.pk)
    if loan.fine_status != Fine.DUE:
        raise LibraryError("There is no fine due on this loan.")
    note = (note or "").strip()
    if action == "paid":
        loan.fine_status = Fine.PAID
    elif action == "waived":
        if not note:
            raise LibraryError("A note is required to waive a fine.")
        loan.fine_status = Fine.WAIVED
    else:
        raise LibraryError("Invalid action.")
    if note:
        loan.fine_note = note[:255]
    loan.save(update_fields=["fine_status", "fine_note", "updated_at"])
    return loan


# --------------------------------------------------------------- reporting ---
def overdue_loans(school):
    today = local_today(school)
    loans = list(
        Loan.all_objects.filter(school=school, closed_on__isnull=True, due_date__lt=today)
        .select_related("copy__book", "student", "user").order_by("due_date", "id")
    )
    for loan in loans:
        loan.days_late = (today - loan.due_date).days
    return loans


def dashboard_stats(school):
    today = local_today(school)
    open_qs = Loan.all_objects.filter(school=school, closed_on__isnull=True)
    fines = Loan.all_objects.filter(school=school, fine_status=Fine.DUE).aggregate(
        s=Sum("fine_amount"))["s"]
    return {"out": open_qs.count(), "overdue": open_qs.filter(due_date__lt=today).count(),
            "fines_due": fines or ZERO}