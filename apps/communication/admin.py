from django.contrib import admin

from .models import Announcement, MessageLog, Notification


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Announcement)
class AnnouncementAdmin(ReadOnlyAdmin):
    list_display = ("title", "audience", "school", "sent_count", "failed_count", "created_at")
    list_filter = ("school", "audience")


@admin.register(MessageLog)
class MessageLogAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "channel", "purpose", "recipient_name", "status", "school")
    list_filter = ("school", "channel", "status", "purpose")


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "user", "title", "read_at", "school")
    list_filter = ("school",)