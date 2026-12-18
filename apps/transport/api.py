import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from .models import Stop
from apps.audit.services import log as audit_log

from . import services

MAX_BODY = 50_000


def _err(detail, status=400):
    return JsonResponse({"result": "error", "detail": detail}, status=status)


def driver_api(view):
    @csrf_exempt
    def wrapper(request, *args, **kwargs):
        user = services.authenticate_driver(request.META.get("HTTP_X_DRIVER_TOKEN", ""))
        if user is None:
            return _err("Invalid driver token.", 401)
        if len(request.body) > MAX_BODY:
            return _err("Request too large.")
        body = {}
        if request.method == "POST" and request.body:
            try:
                body = json.loads(request.body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return _err("Invalid JSON.")
            if not isinstance(body, dict):
                return _err("Invalid JSON.")
        try:
            return view(request, user, body, *args, **kwargs)
        except services.TransportError as exc:
            return _err(str(exc))
    wrapper.__name__ = view.__name__
    return wrapper


@driver_api
@require_http_methods(["GET"])
def my_route(request, user, body):
    route = services.driver_route(user)
    if route is None:
        return _err("No route is assigned to you.", 404)
    return JsonResponse({"result": "ok", "route": route.name,
                         "vehicle": route.vehicle.reg_no if route.vehicle else "",
                         "stops": [{"order": s.order, "name": s.name,
                                    "time": s.planned_time.strftime("%H:%M") if s.planned_time else ""}
                                   for s in Stop.all_objects.filter(route=route)]})


@driver_api
@require_http_methods(["POST"])
def trip_start(request, user, body):
    trip = services.start_trip(user, body.get("kind"))
    audit_log("TRIP_STARTED", school=user.school, user=user, object_type="Trip", object_id=trip.pk,
              message=f"Trip {trip.kind} started on {trip.route.name}")
    return JsonResponse({"result": "ok", "trip_id": trip.pk}, status=201)


@driver_api
@require_http_methods(["GET"])
def boarding(request, user, body, trip_id):
    trip = services.own_trip(user, trip_id)
    return JsonResponse({"result": "ok", "ended": trip.ended_at is not None,
                         "students": services.boarding_list(trip)})


@driver_api
@require_http_methods(["POST"])
def boarding_mark(request, user, body, trip_id):
    trip = services.own_trip(user, trip_id)
    raw = body.get("marks")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 200:
        return _err("Send 1 to 200 marks.")
    entries = []
    for item in raw:
        if not isinstance(item, dict) or isinstance(item.get("student_id"), bool) or not isinstance(item.get("student_id"), int):
            return _err("Each mark needs a numeric student_id.")
        entries.append((item["student_id"], item.get("boarded")))
    return JsonResponse({"result": "ok", "changed": services.mark_boarding(trip, entries)})


@driver_api
@require_http_methods(["POST"])
def trip_end(request, user, body, trip_id):
    services.end_trip(services.own_trip(user, trip_id))
    return JsonResponse({"result": "ok"})


@driver_api
@require_http_methods(["POST"])
def sos(request, user, body):
    trip_id = body.get("trip_id")
    alert = services.raise_sos(user, trip_id=trip_id if isinstance(trip_id, int) and not isinstance(trip_id, bool) else None,
                               lat=body.get("lat"), lon=body.get("lon"), note=body.get("note", ""))
    audit_log("SOS_RAISED", school=user.school, user=user, object_type="SosAlert", object_id=alert.pk,
              message="Driver raised an SOS alert")
    return JsonResponse({"result": "ok", "alert_id": alert.pk}, status=201)

@driver_api
@require_http_methods(["POST"])
def pings(request, user, body, trip_id):
    trip = services.own_trip(user, trip_id)
    raw = body.get("pings")
    if not isinstance(raw, list) or not 1 <= len(raw) <= services.MAX_PINGS:
        return _err(f"Send 1 to {services.MAX_PINGS} pings.")
    return JsonResponse({"result": "ok", **services.record_pings(trip, raw)})