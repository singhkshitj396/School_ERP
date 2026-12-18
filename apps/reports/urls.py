from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("attendance/", views.attendance_register, name="attendance_register"),
    path("low-attendance/", views.low_attendance, name="low_attendance"),
    path("graduate/", views.graduate, name="graduate"),
    path("graduate/run/", views.graduate_run, name="graduate_run"),
]