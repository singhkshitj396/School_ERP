from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Count, Sum

from apps.fees import services as fee_services
from apps.fees.models import Concession, Invoice, InvoiceLine
from apps.students.models import Student

from .models import Allocation, Hostel, Room

CENT = Decimal("0.01")


class HostelError(Exception):
    pass


def gender_ok(kind, gender):
    if kind == Hostel.Kind.BOYS:
        return gender == "M"
    if kind == Hostel.Kind.GIRLS:
        return gender == "F"
    return True


def open_count(room):
    return Allocation.all_objects.filter(room=room, end_date__isnull=True).count()


def room_rows(rooms):
    ids = [r.pk for r in rooms]
    used = dict(
        Allocation.all_objects.filter(room_id__in=ids, end_date__isnull=True)
        .values("room_id").annotate(n=Count("id")).order_by().values_list("room_id", "n")
    )
    return [{"room": r, "used": used.get(r.pk, 0), "free": max(r.capacity - used.get(r.pk, 0), 0)}
            for r in rooms]


def hostel_rows(hostels):
    ids = [h.pk for h in hostels]
    beds = dict(
        Room.all_objects.filter(hostel_id__in=ids, is_active=True)
        .values("hostel_id").annotate(s=Sum("capacity")).order_by().values_list("hostel_id", "s")
    )
    used = dict(
        Allocation.all_objects.filter(room__hostel_id__in=ids, end_date__isnull=True)
        .values("room__hostel_id").annotate(n=Count("id")).order_by()
        .values_list("room__hostel_id", "n")
    )
    #return [{"hostel": h, "beds": beds.get(h.pk, 0), "used": used.get(h.pk, 0)} for h in hostels]
    return [{"hostel": h, "beds": beds.get(h.pk, 0), "used": used.get(h.pk, 0),
             "free": max(beds.get(h.pk, 0) - used.get(h.pk, 0), 0)} for h in hostels]

@transaction.atomic
def allocate_student(*, school, admission_no, room, by):
    room = (Room.all_objects.select_for_update().select_related("hostel")
            .filter(pk=room.pk, school=school).first())
    if room is None:
        raise HostelError("Invalid room.")
    if not room.is_active or not room.hostel.is_active:
        raise HostelError("This room or hostel is not active.")
    student = Student.all_objects.filter(
        school=school, admission_no__iexact=(admission_no or "").strip()).first()
    if student is None:
        raise HostelError("No student has this admission number.")
    if student.status != Student.Status.ENROLLED:
        raise HostelError("This student is not currently enrolled.")
    if not gender_ok(room.hostel.kind, student.gender):
        raise HostelError(f"This student cannot be placed in a {room.hostel.get_kind_display().lower()} hostel.")
    if Allocation.all_objects.filter(student=student, end_date__isnull=True).exists():
        raise HostelError("This student already has a room. Vacate it first.")
    if open_count(room) >= room.capacity:
        raise HostelError(f"Room {room.number} is full ({room.capacity} beds).")
    return Allocation.all_objects.create(
        school=school, student=student, room=room,
        start_date=fee_services.local_today(school), allocated_by=by)


@transaction.atomic
def vacate(allocation, *, reason=""):
    allocation = (Allocation.all_objects.select_for_update().select_related("school")
                  .get(pk=allocation.pk))
    if allocation.end_date is not None:
        raise HostelError("This allocation is already closed.")
    allocation.end_date = fee_services.local_today(allocation.school)
    allocation.vacate_reason = (reason or "").strip()[:255]
    allocation.save(update_fields=["end_date", "vacate_reason", "updated_at"])
    return allocation


@transaction.atomic
def generate_hostel_invoices(*, school, fee_head, amount, title, due_date):
    """Returns (created, skipped). Residents already invoiced with this title are skipped."""
    title = (title or "").strip()
    if not title:
        raise HostelError("A title is required.")
    if fee_head.school_id != school.pk:
        raise HostelError("Invalid fee head.")
    amount = Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise HostelError("The amount must be greater than zero.")
    session = school.current_session
    if session is None:
        raise HostelError("Set a current academic session first.")
    today = fee_services.local_today(school)
    if due_date < today:
        raise HostelError("The due date cannot be in the past.")

    residents = list(
        Allocation.all_objects.filter(
            school=school, end_date__isnull=True, student__status=Student.Status.ENROLLED
        ).select_related("student").order_by("student__first_name", "student_id"))
    students = {}
    for a in residents:
        students.setdefault(a.student_id, a.student)
    ids = list(students)
    already = set(
        Invoice.all_objects.filter(school=school, session=session, title=title, student_id__in=ids)
        .exclude(status=Invoice.Status.CANCELLED).values_list("student_id", flat=True))
    concessions = {
        c.student_id: c for c in Concession.all_objects.filter(
            school=school, session=session, fee_head=fee_head, student_id__in=ids)}
    created = 0
    for sid, student in students.items():
        if sid in already:
            continue
        discount = fee_services.compute_discount(amount, concessions.get(sid))
        total = amount - discount
        invoice = Invoice.all_objects.create(
            school=school, student=student, session=session,
            invoice_no=f"INV-{fee_services.next_number(school, 'invoice'):06d}", title=title,
            issue_date=today, due_date=due_date, total_amount=total,
            status=Invoice.Status.PAID if total <= 0 else Invoice.Status.UNPAID)
        InvoiceLine.all_objects.create(
            school=school, invoice=invoice, fee_head=fee_head, description=fee_head.name,
            amount=amount, discount=discount)
        created += 1
    return created, len(students) - created


def dashboard_stats(school):
    beds = (Room.all_objects.filter(school=school, is_active=True, hostel__is_active=True)
            .aggregate(s=Sum("capacity"))["s"] or 0)
    residents = Allocation.all_objects.filter(school=school, end_date__isnull=True).count()
    return {"residents": residents, "beds": beds, "free": max(beds - residents, 0)}