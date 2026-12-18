import hashlib
import math
import secrets
from datetime import timedelta
from apps.attendance.models import StudentAttendanceMark
from django.db import transaction
from django.utils import timezone
from datetime import datetime

from apps.communication.models import Notification
from apps.hr import services as hr_services
from apps.tenants.models import School
from apps.accounts.models import User
from apps.attendance import services as attendance_services
from apps.students.models import Student

from .models import (
    BoardingMark, DriverToken, Route, SosAlert, Stop, StudentTransport, Trip, Vehicle,
    LocationPing, ReminderLog,
)

DOC_WARN_DAYS = 30


class TransportError(Exception):
    pass


def local_today(school):
    return attendance_services.local_today(school)


def driver_queryset(school):
    return User.objects.filter(school=school, is_active=True, role__code="driver").order_by("first_name", "username")


# --------------------------------------------------------------- documents ---
def expiring_documents(school):
    today = local_today(school)
    limit = today + timedelta(days=DOC_WARN_DAYS)
    rows = []
    for vehicle in Vehicle.all_objects.filter(school=school, is_active=True):
        for field, label in Vehicle.DOC_FIELDS:
            expiry = getattr(vehicle, field)
            if expiry is not None and expiry <= limit:
                rows.append({"vehicle": vehicle, "document": label, "expiry": expiry,
                             "expired": expiry < today, "days": (expiry - today).days})
    rows.sort(key=lambda r: r["expiry"])
    return rows


def dashboard_stats(school):
    today = local_today(school)
    return {
        "trips": Trip.all_objects.filter(school=school, date=today).count(),
        "docs_due": len(expiring_documents(school)),
        "sos_open": SosAlert.all_objects.filter(school=school, resolved_at__isnull=True).count(),
    }


# ------------------------------------------------------------- assignments ---
#@transaction.atomic
#def assign_student(*, school, admission_no, stop):
#    student = Student.all_objects.filter(school=school, admission_no__iexact=(admission_no or "").strip()).first()
#    if student is None:
#        raise TransportError("No student has this admission number.")
#    if student.status != Student.Status.ENROLLED:
#        raise TransportError("This student is not currently enrolled.")
#    if stop.school_id != school.pk:
#        raise TransportError("Invalid stop.")
#    route = Route.all_objects.select_related("vehicle").get(pk=stop.route_id)
#    if route.vehicle_id is None:
#        raise TransportError("Give the route a vehicle before assigning students.")
#    current = StudentTransport.all_objects.filter(stop__route=route).exclude(student=student).count()
#    if current >= route.vehicle.capacity:
#        raise TransportError(f"The vehicle capacity of {route.vehicle.capacity} is full.")
#    obj, _ = StudentTransport.all_objects.update_or_create(
#        student=student, defaults={"school": school, "stop": stop})
#    return obj

@transaction.atomic
def assign_student(*, school, admission_no, stop, drop_stop=None):
    student = Student.all_objects.filter(school=school, admission_no__iexact=(admission_no or "").strip()).first()
    if student is None:
        raise TransportError("No student has this admission number.")
    if student.status != Student.Status.ENROLLED:
        raise TransportError("This student is not currently enrolled.")
    if stop.school_id != school.pk:
        raise TransportError("Invalid stop.")
    if drop_stop is not None:
        if drop_stop.school_id != school.pk or drop_stop.route_id != stop.route_id:
            raise TransportError("The drop stop must be on the same route as the pick-up stop.")
        if drop_stop.pk == stop.pk:
            drop_stop = None
    route = Route.all_objects.select_related("vehicle").get(pk=stop.route_id)
    if route.vehicle_id is None:
        raise TransportError("Give the route a vehicle before assigning students.")
    current = StudentTransport.all_objects.filter(stop__route=route).exclude(student=student).count()
    if current >= route.vehicle.capacity:
        raise TransportError(f"The vehicle capacity of {route.vehicle.capacity} is full.")
    obj, _ = StudentTransport.all_objects.update_or_create(
        student=student, defaults={"school": school, "stop": stop, "drop_stop": drop_stop})
    return obj

# ------------------------------------------------------------------ tokens ---
def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_driver_token(user):
    if user.school_id is None or user.role is None or user.role.code != "driver":
        raise TransportError("Only users with the Driver role can get a token.")
    token = "dt_" + secrets.token_urlsafe(32)
    DriverToken.all_objects.create(school=user.school, user=user, token_hash=hash_token(token))
    return token


def authenticate_driver(token):
    if not token:
        return None
    row = (DriverToken.all_objects.select_related("user", "school")
           .filter(token_hash=hash_token(token), is_active=True).first())
    if row is None or not row.user.is_active or not row.school.is_active:
        return None
    DriverToken.all_objects.filter(pk=row.pk).update(last_used_at=timezone.now())
    return row.user


# ------------------------------------------------------------------- trips ---
def driver_route(user):
    return Route.all_objects.filter(school=user.school, driver=user, is_active=True).first()


@transaction.atomic
def start_trip(user, kind):
    if kind not in Trip.Kind.values:
        raise TransportError("Invalid trip type.")
    route = driver_route(user)
    if route is None:
        raise TransportError("No route is assigned to you.")
    today = local_today(user.school)
    if Trip.all_objects.filter(route=route, date=today, kind=kind).exists():
        raise TransportError("This trip was already started today.")
    return Trip.all_objects.create(school=user.school, route=route, driver=user, kind=kind, date=today)


def own_trip(user, trip_id):
    trip = Trip.all_objects.select_related("route").filter(pk=trip_id, driver=user, school=user.school).first()
    if trip is None:
        raise TransportError("Trip not found.")
    return trip


def current_marks(trip):
    out = {}
    for mark in BoardingMark.all_objects.filter(trip=trip).order_by("id"):
        out[mark.student_id] = mark.boarded
    return out


def boarding_list(trip):
    marks = current_marks(trip)
    links = (StudentTransport.all_objects.filter(stop__route=trip.route_id)
             .select_related("student", "stop", "drop_stop"))
    rows = []
    for link in links:
        stop = link.drop_stop if (trip.kind == Trip.Kind.AFTERNOON and link.drop_stop_id) else link.stop
        rows.append({"student_id": link.student_id, "name": link.student.full_name, "stop": stop.name,
                     "stop_order": stop.order, "boarded": marks.get(link.student_id)})
    rows.sort(key=lambda r: (r["stop_order"], r["name"]))
    return rows

@transaction.atomic
def move_stop(stop, direction):
    stops = list(Stop.all_objects.filter(route_id=stop.route_id).order_by("order", "id"))
    ids = [s.pk for s in stops]
    if stop.pk not in ids or direction not in ("up", "down"):
        raise TransportError("Invalid move.")
    index = ids.index(stop.pk)
    other_index = index - 1 if direction == "up" else index + 1
    if other_index < 0 or other_index >= len(stops):
        raise TransportError("The stop is already at the " + ("top." if direction == "up" else "bottom."))
    a, b = stops[index], stops[other_index]
    temp = max(s.order for s in stops) + 1
    if temp > 32767:
        raise TransportError("Stop numbers are too large to reorder.")
    order_a, order_b = a.order, b.order
    Stop.all_objects.filter(pk=a.pk).update(order=temp)
    Stop.all_objects.filter(pk=b.pk).update(order=order_a)
    Stop.all_objects.filter(pk=a.pk).update(order=order_b)


@transaction.atomic
def boarding_to_attendance(trip, by=None):
    """Marks boarded students present. Never marks absent, never overwrites an existing mark."""
    if trip.kind != Trip.Kind.MORNING:
        raise TransportError("Only morning trips can mark school attendance.")
    school = trip.school
    boarded = [sid for sid, value in current_marks(trip).items() if value is True]
    result = {"created": 0, "existing": 0, "not_enrolled": 0}
    if not boarded:
        return result
    enrolled = set(Student.all_objects.filter(
        school=school, pk__in=boarded, status=Student.Status.ENROLLED).values_list("pk", flat=True))
    existing = set(StudentAttendanceMark.all_objects.filter(
        school=school, date=trip.date, student_id__in=boarded).values_list("student_id", flat=True))
    for sid in boarded:
        if sid not in enrolled:
            result["not_enrolled"] += 1
        elif sid in existing:
            result["existing"] += 1
        else:
            StudentAttendanceMark.all_objects.create(
                school=school, student_id=sid, date=trip.date,
                status=StudentAttendanceMark.Status.PRESENT, marked_by=by)
            result["created"] += 1
    return result

@transaction.atomic
def mark_boarding(trip, entries):
    """entries: list of (student_id, boarded). Writes a row only when the value changed."""
    if trip.ended_at is not None:
        raise TransportError("This trip has ended.")
    allowed = set(StudentTransport.all_objects.filter(stop__route=trip.route_id).values_list("student_id", flat=True))
    for student_id, boarded in entries:
        if student_id not in allowed:
            raise TransportError("A student is not assigned to this route.")
        if not isinstance(boarded, bool):
            raise TransportError("Boarding must be true or false.")
    marks, changed = current_marks(trip), 0
    for student_id, boarded in entries:
        if marks.get(student_id) is not boarded:
            BoardingMark.all_objects.create(school=trip.school, trip=trip, student_id=student_id, boarded=boarded)
            marks[student_id] = boarded
            changed += 1
    return changed


def end_trip(trip):
    if trip.ended_at is not None:
        raise TransportError("This trip has already ended.")
    trip.ended_at = timezone.now()
    trip.save(update_fields=["ended_at", "updated_at"])
    return trip


def raise_sos(user, *, trip_id=None, lat=None, lon=None, note=""):
    def ok(value, limit):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and abs(value) <= limit
    trip = None
    if trip_id is not None:
        trip = Trip.all_objects.filter(pk=trip_id, driver=user, school=user.school).first()
    return SosAlert.all_objects.create(
        school=user.school, driver=user, trip=trip,
        latitude=lat if ok(lat, 90) else None, longitude=lon if ok(lon, 180) else None,
        note=str(note or "")[:200])

MAX_PINGS = 100
PING_MAX_AGE = timedelta(hours=24)
PING_SLACK = timedelta(minutes=5)
LIVE_WINDOW = timedelta(minutes=30)
REMINDER_LEVELS = [(10, 1), (20, 2), (30, 3)]   # (minutes late, level)
REMINDER_STOP_AFTER_MIN = 180


def _num(value, limit):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and abs(value) <= limit)


def _parse_ping(item, now):
    if not isinstance(item, dict):
        return None
    lat, lon = item.get("lat"), item.get("lon")
    if not (_num(lat, 90) and _num(lon, 180)):
        return None
    raw = item.get("at")
    if raw is None:
        at = now
    else:
        if not isinstance(raw, str):
            return None
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if at.tzinfo is None:
            return None
    if at < now - PING_MAX_AGE or at > now + PING_SLACK:
        return None
    return float(lat), float(lon), at


@transaction.atomic
def record_pings(trip, items):
    now = timezone.now()
    parsed, rejected = [], 0
    for item in items:
        p = _parse_ping(item, now)
        if p is None or (trip.ended_at is not None and p[2] > trip.ended_at + PING_SLACK):
            rejected += 1
        else:
            parsed.append(p)
    existing = set(LocationPing.all_objects.filter(
        trip=trip, recorded_at__in=[p[2] for p in parsed]).values_list("recorded_at", flat=True))
    accepted = duplicate = 0
    for lat, lon, at in parsed:
        if at in existing:
            duplicate += 1
            continue
        LocationPing.all_objects.create(
            school_id=trip.school_id, trip=trip, latitude=lat, longitude=lon, recorded_at=at)
        existing.add(at)
        accepted += 1
    return {"accepted": accepted, "rejected": rejected, "duplicate": duplicate}


def live_position(student):
    """What a parent may see. Coordinates only while a trip runs and the ping is fresh."""
    link = StudentTransport.all_objects.select_related("stop__route").filter(student=student).first()
    if link is None:
        return {"state": "not_on_transport"}
    route = link.stop.route
    today = local_today(student.school)
    trip = (Trip.all_objects.filter(route=route, date=today, ended_at__isnull=True)
            .order_by("-started_at").first())
    if trip is None:
        return {"state": "no_trip", "route": route.name}
    ping = LocationPing.all_objects.filter(trip=trip).order_by("-recorded_at", "-id").first()
    if ping is None:
        return {"state": "waiting", "route": route.name}
    if timezone.now() - ping.recorded_at > LIVE_WINDOW:
        return {"state": "stale", "route": route.name, "at": ping.recorded_at}
    return {"state": "live", "route": route.name, "at": ping.recorded_at,
            "maps_url": f"https://www.google.com/maps?q={ping.latitude:.6f},{ping.longitude:.6f}"}


def purge_old_pings(days=30):
    cutoff = timezone.now() - timedelta(days=max(int(days), 1))
    deleted, _detail = LocationPing.all_objects.filter(recorded_at__lt=cutoff).delete()
    return deleted


def _reminder_recipients(school, route, level):
    if level == 1:
        return [route.driver]
    code = "transport_manager" if level == 2 else "school_admin"
    return list(User.objects.filter(school=school, is_active=True, role__code=code))


def run_reminders(school, now=None):
    """Returns the number of notifications created."""
    now = now or timezone.now()
    tz = attendance_services.school_tz(school)
    today = now.astimezone(tz).date()
    # if not hr_services.is_working_day(today, hr_services.holiday_dates(school, today, today)):
    #     return 0
    if not hr_services.is_working_day(today, hr_services.holiday_dates(school, today, today), hr_services.weekly_offs(school)):
        return 0
    sent = 0
    routes = Route.all_objects.filter(school=school, is_active=True, driver__isnull=False).select_related("driver")
    for route in routes:
        first = Stop.all_objects.filter(route=route).order_by("order").first()
        if first is None or first.planned_time is None:
            continue
        if not StudentTransport.all_objects.filter(stop__route=route).exists():
            continue
        if Trip.all_objects.filter(route=route, date=today, kind=Trip.Kind.MORNING).exists():
            continue
        planned = datetime.combine(today, first.planned_time, tzinfo=tz)
        late = (now - planned).total_seconds() / 60
        if late >= REMINDER_STOP_AFTER_MIN:
            continue
        reached = [level for minutes, level in REMINDER_LEVELS if late >= minutes]
        if not reached:
            continue
        with transaction.atomic():
            new = [lvl for lvl in reached if ReminderLog.all_objects.get_or_create(
                school=school, route=route, date=today, level=lvl)[1]]
            if not new:
                continue
            level = max(new)
            prefix = "" if level == 1 else "Escalation: "
            body = (f"{prefix}The morning trip on route '{route.name}' has not started "
                    f"({int(late)} minutes after the planned {first.planned_time:%H:%M}).")
            for user in _reminder_recipients(school, route, level):
                Notification.all_objects.create(
                    school=school, user=user, title=f"Bus not started: {route.name}"[:150], body=body)
                sent += 1
    return sent