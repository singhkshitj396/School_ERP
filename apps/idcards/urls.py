from django.urls import path

from . import views

app_name = "idcards"

urlpatterns = [
    path("", views.card_list, name="list"),
    path("issue/", views.card_issue, name="issue"),
    path("issue-missing/", views.card_issue_missing, name="issue_missing"),
    path("print/", views.card_print, name="print"),
    path("<int:pk>/print/", views.card_print_one, name="print_one"),
    path("<int:pk>/reissue/", views.card_reissue, name="reissue"),
    path("<int:pk>/revoke/", views.card_revoke, name="revoke"),
    path("<int:pk>/photo/", views.card_photo, name="photo"),
    path("verify/<slug:token>/", views.verify, name="verify"),
    path("verify/<slug:token>/photo/", views.verify_photo, name="verify_photo"),
    path("design/", views.design_edit, name="design"),
    path("design/preview/", views.design_preview, name="design_preview"),
]