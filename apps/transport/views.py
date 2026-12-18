from django.contrib import messages
from django.db.models import Count, ProtectedError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school
from apps.students.models import Guardian, Student

from . import services
from .forms import RouteForm, StopForm, VehicleForm
from .models import (
    DriverToken,
    Route,
    SosAlert,
    Stop,
    StudentTransport,
    Trip,
    Vehicle,
)


def _form_page(request, form, title, cancel):
    return render(request, "form_page.html", {
        "form": form,
        "title": title,
        "cancel_url": cancel,
    })


# ------------------------------------------------------------
# VEHICLES
# ------------------------------------------------------------

@erp_permission_required("transport.view")
def vehicles(request):
    return render(request, "transport/vehicles.html", {
        "vehicles": Vehicle.objects.all(),
        "can_manage": request.user.has_erp_perm("transport.manage"),
    })


@erp_permission_required("transport.manage")
def vehicle_create(request):
    school = require_school(request)

    if school is None:
        return redirect("transport:vehicles")

    form = VehicleForm(request.POST or None, school=school)

    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()

        audit_log(
            "VEHICLE_CREATED",
            request=request,
            school=school,
            object_type="Vehicle",
            object_id=obj.pk,
            message=f"Vehicle {obj.reg_no} added",
        )

        messages.success(request, "Vehicle added.")
        return redirect("transport:vehicles")

    return _form_page(
        request, form, "Add a vehicle", "transport:vehicles"
    )


@erp_permission_required("transport.manage")
def vehicle_edit(request, pk):
    obj = get_object_or_404(
        Vehicle.objects.select_related("school"),
        pk=pk,
    )

    form = VehicleForm(
        request.POST or None,
        instance=obj,
        school=obj.school,
    )

    if request.method == "POST" and form.is_valid():
        form.save()

        audit_log(
            "VEHICLE_UPDATED",
            request=request,
            school=obj.school,
            object_type="Vehicle",
            object_id=obj.pk,
            message=f"Vehicle {obj.reg_no} updated",
        )

        messages.success(request, "Vehicle saved.")
        return redirect("transport:vehicles")

    return _form_page(
        request, form, f"Edit {obj.reg_no}", "transport:vehicles"
    )


# ------------------------------------------------------------
# ROUTES
# ------------------------------------------------------------

@erp_permission_required("transport.view")
def routes(request):
    return render(request, "transport/routes.html", {
        "routes": Route.objects.select_related(
            "vehicle", "driver"
        ).annotate(stop_count=Count("stops")),
        "can_manage": request.user.has_erp_perm("transport.manage"),
    })


@erp_permission_required("transport.manage")
def route_create(request):
    school = require_school(request)

    if school is None:
        return redirect("transport:routes")

    form = RouteForm(request.POST or None, school=school)

    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()

        audit_log(
            "ROUTE_CREATED",
            request=request,
            school=school,
            object_type="Route",
            object_id=obj.pk,
            message=f"Route '{obj.name}' created",
        )

        messages.success(request, "Route created. Add its stops.")
        return redirect("transport:route_detail", pk=obj.pk)

    return _form_page(
        request, form, "Add a route", "transport:routes"
    )


@erp_permission_required("transport.manage")
def route_edit(request, pk):
    obj = get_object_or_404(
        Route.objects.select_related("school"),
        pk=pk,
    )

    form = RouteForm(
        request.POST or None,
        instance=obj,
        school=obj.school,
    )

    if request.method == "POST" and form.is_valid():
        form.save()

        audit_log(
            "ROUTE_UPDATED",
            request=request,
            school=obj.school,
            object_type="Route",
            object_id=obj.pk,
            message=f"Route '{obj.name}' updated",
        )

        messages.success(request, "Route saved.")
        return redirect("transport:route_detail", pk=obj.pk)

    return _form_page(
        request, form, f"Edit {obj.name}", "transport:routes"
    )


@erp_permission_required("transport.view")
def route_detail(request, pk):
    route = get_object_or_404(
        Route.objects.select_related(
            "vehicle", "driver", "school"
        ),
        pk=pk,
    )

    stops = list(
        Stop.all_objects.filter(route=route).annotate(
            n=Count("students")
        )
    )

    students = (
        StudentTransport.all_objects
        .filter(stop__route=route)
        .select_related("student", "stop", "drop_stop")
        .order_by("stop__order", "student__first_name")
    )

    can_manage = request.user.has_erp_perm("transport.manage")

    tokens = (
        DriverToken.all_objects
        .filter(school=route.school, user=route.driver)
        .order_by("-id")
        if route.driver_id else []
    )

    return render(request, "transport/route_detail.html", {
        "route": route,
        "stops": stops,
        "students": students,
        "can_manage": can_manage,
        "stop_form": StopForm(route=route) if can_manage else None,
        "tokens_ok": route.driver_id is not None,
        "tokens": tokens,
    })


# ------------------------------------------------------------
# STOPS
# ------------------------------------------------------------

@erp_permission_required("transport.manage")
@require_POST
def stop_add(request, pk):
    route = get_object_or_404(
        Route.objects.select_related("school"),
        pk=pk,
    )

    form = StopForm(request.POST, route=route)

    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = route.school
        obj.route = route
        obj.save()

        messages.success(request, "Stop added.")

    else:
        flash_form_errors(request, form)

    return redirect("transport:route_detail", pk=route.pk)


@erp_permission_required("transport.manage")
@require_POST
def stop_delete(request, pk):
    stop = get_object_or_404(
        Stop.objects.select_related("route"),
        pk=pk,
    )

    route_pk = stop.route_id

    try:
        stop.delete()

    except ProtectedError:
        messages.error(
            request,
            "Students are assigned to this stop. Reassign them first."
        )

    else:
        messages.success(request, "Stop removed.")

    return redirect("transport:route_detail", pk=route_pk)


@erp_permission_required("transport.manage")
@require_POST
def stop_move(request, pk):
    stop = get_object_or_404(
        Stop.objects.select_related("route"),
        pk=pk,
    )

    try:
        services.move_stop(
            stop,
            request.POST.get("direction", ""),
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    return redirect("transport:route_detail", pk=stop.route_id)


# ------------------------------------------------------------
# STUDENT TRANSPORT ASSIGNMENT
# ------------------------------------------------------------

@erp_permission_required("transport.manage")
@require_POST
def assign(request, pk=None):
    school = require_school(request)

    if school is None:
        return redirect("transport:routes")

    raw = request.POST.get("stop", "")

    if not raw.isdigit():
        messages.error(request, "Please select a valid stop.")
        return redirect("transport:routes")

    stop = get_object_or_404(
        Stop.objects.select_related("route"),
        pk=int(raw),
        school=school,
        route__school=school,
    )

    drop = None
    drop_raw = request.POST.get("drop_stop", "")

    if drop_raw:
        if not drop_raw.isdigit():
            messages.error(request, "Invalid drop stop.")
            return redirect(
                "transport:route_detail", pk=stop.route_id
            )

        drop = Stop.objects.filter(
            pk=int(drop_raw),
            school=school,
            route__school=school,
        ).first()

        if drop is None:
            messages.error(request, "Invalid drop stop.")
            return redirect(
                "transport:route_detail", pk=stop.route_id
            )

    try:
        services.assign_student(
            school=school,
            admission_no=request.POST.get("admission_no", ""),
            stop=stop,
            drop_stop=drop,
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    else:
        audit_log(
            "TRANSPORT_ASSIGNED",
            request=request,
            school=school,
            object_type="Stop",
            object_id=stop.pk,
            message=f"A student was assigned to stop '{stop.name}'",
        )

        messages.success(request, "Student assigned.")

    return redirect("transport:route_detail", pk=stop.route_id)


@erp_permission_required("transport.manage")
@require_POST
def unassign(request, pk):
    link = get_object_or_404(
        StudentTransport.objects.select_related("stop"),
        pk=pk,
    )

    route_pk = link.stop.route_id
    link.delete()

    messages.success(request, "Student removed from transport.")

    return redirect("transport:route_detail", pk=route_pk)


# ------------------------------------------------------------
# DRIVER TOKENS
# ------------------------------------------------------------

@erp_permission_required("transport.manage")
def driver_token(request, pk):
    route = get_object_or_404(
        Route.objects.select_related("driver", "school"),
        pk=pk,
    )

    if request.method != "POST":
        messages.info(
            request,
            "Use the 'Create driver app token' button on this page."
        )
        return redirect("transport:route_detail", pk=route.pk)

    if route.driver is None:
        messages.error(
            request,
            "Assign a driver to the route first."
        )
        return redirect("transport:route_detail", pk=route.pk)

    try:
        token = services.create_driver_token(route.driver)

    except services.TransportError as exc:
        messages.error(request, str(exc))
        return redirect("transport:route_detail", pk=route.pk)

    audit_log(
        "DRIVER_TOKEN_CREATED",
        request=request,
        school=route.school,
        object_type="User",
        object_id=route.driver_id,
        message=f"Driver token created for {route.driver.username}",
    )

    return render(request, "transport/token.html", {
        "route": route,
        "token": token,
    })


@erp_permission_required("transport.manage")
@require_POST
def token_revoke(request, pk):
    token = get_object_or_404(
        DriverToken.objects.select_related("user", "school"),
        pk=pk,
    )

    token.is_active = False
    token.save(update_fields=["is_active", "updated_at"])

    audit_log(
        "DRIVER_TOKEN_REVOKED",
        request=request,
        school=token.school,
        object_type="User",
        object_id=token.user_id,
        message=f"A driver token of {token.user.username} was revoked",
    )

    messages.success(
        request,
        "Token revoked. The app using it stops working immediately."
    )

    route = Route.all_objects.filter(
        school=token.school,
        driver=token.user,
    ).first()

    return (
        redirect("transport:route_detail", pk=route.pk)
        if route
        else redirect("transport:routes")
    )

# ------------------------------------------------------------
# TRIPS AND ATTENDANCE
# ------------------------------------------------------------

@erp_permission_required("transport.view")
def trips(request):
    school = require_school(request)

    if school is None:
        return redirect("dashboard:home")

    today = services.local_today(school)
    rows = []

    for trip in (
        Trip.all_objects
        .filter(school=school, date=today)
        .select_related("route", "driver")
    ):
        board = services.boarding_list(trip)

        rows.append({
            "trip": trip,
            "total": len(board),
            "boarded": sum(
                1 for b in board if b["boarded"] is True
            ),
            "absent": sum(
                1 for b in board if b["boarded"] is False
            ),
            "unmarked": sum(
                1 for b in board if b["boarded"] is None
            ),
        })

    return render(request, "transport/trips.html", {
        "rows": rows,
        "today": today,
        "can_apply": (
            request.user.has_erp_perm("transport.manage")
            and request.user.has_erp_perm("attendance.mark_students")
        ),
    })


@erp_permission_required(
    "transport.manage",
    "attendance.mark_students",
)
@require_POST
def trip_apply_attendance(request, pk):
    trip = get_object_or_404(
        Trip.objects.select_related("route", "school"),
        pk=pk,
    )

    try:
        result = services.boarding_to_attendance(
            trip,
            by=request.user,
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    else:
        audit_log(
            "BOARDING_TO_ATTENDANCE",
            request=request,
            school=trip.school,
            object_type="Trip",
            object_id=trip.pk,
            message=f"Boarding applied to attendance on {trip.route.name}",
            metadata=result,
        )

        messages.success(
            request,
            f"{result['created']} marked present, "
            f"{result['existing']} already had a mark, "
            f"{result['not_enrolled']} not enrolled."
        )

    return redirect("transport:trips")


# ------------------------------------------------------------
# ALERTS AND SOS
# ------------------------------------------------------------

@erp_permission_required("transport.view")
def alerts(request):
    school = require_school(request)

    if school is None:
        return redirect("dashboard:home")

    return render(request, "transport/alerts.html", {
        "docs": services.expiring_documents(school),
        "sos": (
            SosAlert.all_objects
            .filter(school=school)
            .select_related("driver")[:50]
        ),
        "can_manage": request.user.has_erp_perm("transport.manage"),
    })


@erp_permission_required("transport.manage")
@require_POST
def sos_resolve(request, pk):
    alert = get_object_or_404(
        SosAlert.objects.select_related("driver"),
        pk=pk,
    )

    if alert.resolved_at is None:
        alert.resolved_at = timezone.now()
        alert.resolved_by = request.user

        alert.save(update_fields=[
            "resolved_at",
            "resolved_by",
            "updated_at",
        ])

        audit_log(
            "SOS_RESOLVED",
            request=request,
            school=alert.school,
            object_type="SosAlert",
            object_id=alert.pk,
            message="SOS alert resolved",
        )

        messages.success(request, "Alert resolved.")

    return redirect("transport:alerts")


# ------------------------------------------------------------
# PARENT TRACKING
# ------------------------------------------------------------

@erp_permission_required("portal.view_children")
def parent_track(request, pk):
    guardian = Guardian.objects.filter(
        user=request.user
    ).first()

    students = (
        Student.objects.filter(
            guardian_links__guardian=guardian
        ).distinct()
        if guardian
        else Student.objects.none()
    )

    student = get_object_or_404(
        students.select_related("school"),
        pk=pk,
    )

    response = render(
        request,
        "transport/parent_track.html",
        {
            "student": student,
            "pos": services.live_position(student),
        },
    )

    response["Cache-Control"] = "no-store"

    return response


# ------------------------------------------------------------
# HELPER
# ------------------------------------------------------------

def _float(raw):
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------
# DRIVER DASHBOARD
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
def drive(request):
    user = request.user
    route = services.driver_route(user)

    trips_today = []
    active = None

    if route is not None:
        today = services.local_today(user.school)

        trips_today = list(
            Trip.all_objects
            .filter(route=route, date=today)
            .order_by("started_at")
        )

        active = next(
            (
                t for t in reversed(trips_today)
                if t.ended_at is None
            ),
            None,
        )

    started = {t.kind for t in trips_today}

    return render(request, "transport/drive.html", {
        "route": route,
        "trips": trips_today,
        "active": active,
        "board": (
            services.boarding_list(active)
            if active else []
        ),
        "can_start": [
            (k, label)
            for k, label in Trip.Kind.choices
            if k not in started
        ],
    })


# ------------------------------------------------------------
# START TRIP
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
@require_POST
def drive_start(request):
    try:
        trip = services.start_trip(
            request.user,
            request.POST.get("kind", ""),
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    else:
        audit_log(
            "TRIP_STARTED",
            request=request,
            school=request.user.school,
            object_type="Trip",
            object_id=trip.pk,
            message=f"Trip {trip.kind} started on {trip.route.name}",
        )

        messages.success(request, "Trip started.")

    return redirect("transport:drive")


# ------------------------------------------------------------
# STUDENT BOARDING
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
@require_POST
def drive_board(request, trip_id):
    try:
        trip = services.own_trip(
            request.user,
            trip_id,
        )

        raw = request.POST.get("student_id", "")

        if not raw.isdigit():
            raise services.TransportError("Invalid student.")

        services.mark_boarding(
            trip,
            [(
                int(raw),
                request.POST.get("boarded") == "1",
            )],
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    return redirect("transport:drive")


# ------------------------------------------------------------
# END TRIP
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
@require_POST
def drive_end(request, trip_id):
    try:
        services.end_trip(
            services.own_trip(request.user, trip_id)
        )

    except services.TransportError as exc:
        messages.error(request, str(exc))

    else:
        messages.success(request, "Trip ended.")

    return redirect("transport:drive")


# ------------------------------------------------------------
# LIVE LOCATION PING
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
@require_POST
def drive_ping(request, trip_id):
    try:
        trip = services.own_trip(
            request.user,
            trip_id,
        )

    except services.TransportError as exc:
        return JsonResponse({
            "result": "error",
            "detail": str(exc),
        }, status=400)

    result = services.record_pings(
        trip,
        [{
            "lat": _float(request.POST.get("lat")),
            "lon": _float(request.POST.get("lon")),
        }],
    )

    return JsonResponse({
        "result": "ok",
        **result,
    })


# ------------------------------------------------------------
# DRIVER SOS
# ------------------------------------------------------------

@erp_permission_required("transport.drive")
@require_POST
def drive_sos(request):
    raw = request.POST.get("trip_id", "")

    alert = services.raise_sos(
        request.user,
        trip_id=int(raw) if raw.isdigit() else None,
        lat=_float(request.POST.get("lat")),
        lon=_float(request.POST.get("lon")),
        note=request.POST.get("note", ""),
    )

    audit_log(
        "SOS_RAISED",
        request=request,
        school=request.user.school,
        object_type="SosAlert",
        object_id=alert.pk,
        message="Driver raised an SOS alert",
    )

    messages.success(request, "SOS sent to the school.")

    return redirect("transport:drive")