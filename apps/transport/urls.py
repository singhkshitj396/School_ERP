from django.urls import path

from . import api, views

app_name = "transport"

urlpatterns = [
    path("vehicles/", views.vehicles, name="vehicles"),
    path("vehicles/new/", views.vehicle_create, name="vehicle_create"),
    path("vehicles/<int:pk>/edit/", views.vehicle_edit, name="vehicle_edit"),
    path("", views.routes, name="routes"),
    path("routes/new/", views.route_create, name="route_create"),
    path("routes/<int:pk>/", views.route_detail, name="route_detail"),
    path("routes/<int:pk>/edit/", views.route_edit, name="route_edit"),
    path("routes/<int:pk>/stops/add/", views.stop_add, name="stop_add"),
    path("routes/<int:pk>/token/", views.driver_token, name="driver_token"),
    path("stops/<int:pk>/delete/", views.stop_delete, name="stop_delete"),
    path("assign/", views.assign, name="assign"),
    path("assignments/<int:pk>/remove/", views.unassign, name="unassign"),
    path("trips/", views.trips, name="trips"),
    path("alerts/", views.alerts, name="alerts"),
    path("alerts/<int:pk>/resolve/", views.sos_resolve, name="sos_resolve"),
    # driver API
    path("api/route/", api.my_route, name="api_route"),
    path("api/trips/start/", api.trip_start, name="api_trip_start"),
    path("api/trips/<int:trip_id>/boarding/", api.boarding, name="api_boarding"),
    path("api/trips/<int:trip_id>/boarding/mark/", api.boarding_mark, name="api_boarding_mark"),
    path("api/trips/<int:trip_id>/end/", api.trip_end, name="api_trip_end"),
    path("api/sos/", api.sos, name="api_sos"),
    path("tokens/<int:pk>/revoke/", views.token_revoke, name="token_revoke"),
    path("stops/<int:pk>/move/", views.stop_move, name="stop_move"),
    path("trips/<int:pk>/attendance/", views.trip_apply_attendance, name="trip_apply_attendance"),
    #Ping
    path("api/trips/<int:trip_id>/pings/", api.pings, name="api_pings"),
    path("track/<int:pk>/", views.parent_track, name="parent_track"),
    path("drive/", views.drive, name="drive"),
    path("drive/start/", views.drive_start, name="drive_start"),
    path("drive/sos/", views.drive_sos, name="drive_sos"),
    path("drive/trips/<int:trip_id>/board/", views.drive_board, name="drive_board"),
    path("drive/trips/<int:trip_id>/end/", views.drive_end, name="drive_end"),
    path("drive/trips/<int:trip_id>/ping/", views.drive_ping, name="drive_ping"),
]