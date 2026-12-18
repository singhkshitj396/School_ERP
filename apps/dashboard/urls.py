from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("switch-school/", views.switch_school, name="switch_school"),
]