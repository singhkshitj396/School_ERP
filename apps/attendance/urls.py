from django.urls import path

from . import views

app_name = "attendance"

urlpatterns = [
    path("me/", views.my_punch, name="my_punch"),
    path("staff/", views.staff_day, name="staff_day"),
    path("staff/manual/", views.manual_punch, name="manual_punch"),
    path("log/", views.punch_log, name="punch_log"),
    path("zones/", views.zone_list, name="zone_list"),
    path("zones/new/", views.zone_create, name="zone_create"),
    path("zones/<int:pk>/delete/", views.zone_delete, name="zone_delete"),
    path("settings/", views.settings_edit, name="settings"),
    path("students/", views.student_sections, name="student_sections"),
    path("students/<int:section_pk>/", views.student_mark, name="student_mark"),
]