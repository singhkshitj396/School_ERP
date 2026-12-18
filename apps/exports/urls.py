from django.urls import path

from . import views

app_name = "exports"

urlpatterns = [
    path("", views.home, name="home"),
    path("students/", views.students_export, name="students"),
    path("staff/", views.staff_export, name="staff"),
    path("toppers/", views.toppers_export, name="toppers"),
]