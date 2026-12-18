from django.urls import path

from . import views

app_name = "hostel"

urlpatterns = [
    path("", views.hostels, name="hostels"),
    path("new/", views.hostel_create, name="hostel_create"),
    path("<int:pk>/", views.hostel_detail, name="hostel_detail"),
    path("<int:pk>/edit/", views.hostel_edit, name="hostel_edit"),
    path("<int:hostel_pk>/rooms/new/", views.room_create, name="room_create"),
    path("rooms/<int:pk>/edit/", views.room_edit, name="room_edit"),
    path("allocate/", views.allocate, name="allocate"),
    path("allocations/", views.allocations, name="allocations"),
    path("allocations/<int:pk>/vacate/", views.vacate, name="vacate"),
    path("fees/", views.hostel_fees, name="hostel_fees"),
]