from django.urls import path

from . import views, views_more

app_name = "biometrics"

urlpatterns = [
    path("devices/", views.device_list, name="device_list"),
    path("devices/new/", views.device_create, name="device_create"),
    path("devices/<int:pk>/toggle/", views.device_toggle, name="device_toggle"),
    path("faces/", views.template_list, name="template_list"),
    path("faces/<int:user_pk>/delete/", views.template_delete, name="template_delete"),
    path("api/enroll/", views.enroll_api, name="enroll_api"),
    path("api/kiosk/punch/", views.kiosk_punch, name="kiosk_punch"),
    path("student-faces/", views_more.student_template_list, name="student_template_list"),
    path("student-faces/<int:student_pk>/delete/", views_more.student_template_delete, name="student_template_delete"),
    path("anomalies/", views_more.anomalies_view, name="anomalies"),
]