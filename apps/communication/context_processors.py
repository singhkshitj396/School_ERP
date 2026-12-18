from .models import Notification


def notification_count(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"unread_notifications": 0}
    return {
        "unread_notifications": Notification.all_objects.filter(
            user=user, read_at__isnull=True
        ).count()
    }