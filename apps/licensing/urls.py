from django.urls import path

from . import views

app_name = "licensing"

urlpatterns = [
    path("", views.licenses, name="licenses"),
    path("generate/", views.generate, name="generate"),
    path("<int:pk>/revoke/", views.revoke, name="revoke"),
    path("my/", views.license_page, name="license"),
    path("my/redeem/", views.redeem, name="redeem"),
    path("expired/", views.expired, name="expired"),
]