from django.urls import path

from . import views

app_name = "communication"

urlpatterns = [
    path("inbox/", views.inbox, name="inbox"),
    path("inbox/<int:pk>/read/", views.mark_read, name="mark_read"),
    path("inbox/read-all/", views.mark_all_read, name="mark_all_read"),
    path("announcements/", views.announcement_list, name="announcements"),
    path("announcements/new/", views.announce, name="announce"),
    path("log/", views.message_log, name="log"),
    path("fee-reminders/", views.fee_reminders, name="fee_reminders"),
]