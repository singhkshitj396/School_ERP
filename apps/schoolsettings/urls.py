from django.urls import path

from . import views

app_name = "schoolsettings"

urlpatterns = [
    path("", views.hub, name="hub"),
    path("profile/", views.profile, name="profile"),
]