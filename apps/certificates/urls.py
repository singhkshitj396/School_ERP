from django.urls import path

from . import views

app_name = "certificates"

urlpatterns = [
    path("", views.certificate_list, name="list"),
    path("issue/", views.certificate_issue, name="issue"),
    path("<int:pk>/print/", views.certificate_print, name="print"),
    path("<int:pk>/revoke/", views.certificate_revoke, name="revoke"),
    path("verify/<slug:token>/", views.verify, name="verify"),
]