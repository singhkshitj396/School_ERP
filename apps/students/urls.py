from django.urls import path

from . import views, views_records

app_name = "students"

urlpatterns = [
    path("", views.student_list, name="list"),
    path("new/", views.student_create, name="new"),
    path("promote/", views.promote, name="promote"),
    path("<int:pk>/", views.student_detail, name="detail"),
    path("<int:pk>/edit/", views.student_edit, name="edit"),
    path("<int:pk>/enrollment/", views.student_enrollment_edit, name="enrollment_edit"),
    path("<int:pk>/status/", views.student_status, name="status"),
    path("<int:pk>/guardians/add/", views.guardian_add, name="guardian_add"),
    path("guardian-links/<int:link_pk>/remove/", views.guardian_remove, name="guardian_remove"),
    path("guardians/<int:pk>/create-login/", views.guardian_create_login, name="guardian_create_login"),
    path("applications/", views.application_list, name="application_list"),
    path("applications/new/", views.application_create, name="application_create"),
    path("applications/<int:pk>/status/", views.application_status, name="application_status"),
    path("applications/<int:pk>/convert/", views.application_convert, name="application_convert"),
    path("portal/", views.portal_children, name="portal_children"),
    path("portal/<int:pk>/", views.portal_child, name="portal_child"),
    # personal records (6a-3)
    path("<int:pk>/records/", views_records.student_records, name="records"),
    path("<int:pk>/photo/", views_records.student_photo, name="photo"),
    path("<int:pk>/personal/", views_records.student_personal_edit, name="personal_edit"),
    path("<int:pk>/documents/add/", views_records.student_document_upload, name="student_document_upload"),
    path("guardians/<int:pk>/details/", views_records.guardian_details_edit, name="guardian_details_edit"),
    path("guardians/<int:pk>/photo/", views_records.guardian_photo, name="guardian_photo"),
    path("guardians/<int:pk>/documents/add/", views_records.guardian_document_upload, name="guardian_document_upload"),
    path("documents/<slug:kind>/<int:pk>/file/", views_records.document_file, name="document_file"),
    path("documents/<slug:kind>/<int:pk>/delete/", views_records.document_delete, name="document_delete"),
    path("reveal/<slug:kind>/<int:pk>/<slug:which>/", views_records.reveal, name="reveal"),
]