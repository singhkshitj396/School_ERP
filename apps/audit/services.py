import logging

from .models import AuditLog

logger = logging.getLogger(__name__)


def get_client_ip(request):
    # REMOTE_ADDR only. X-Forwarded-For can be forged unless a trusted proxy sets it.
    return request.META.get("REMOTE_ADDR") or None


def log(action, *, request=None, user=None, school=None, username="",
        object_type="", object_id="", message="", metadata=None):
    """Write one audit entry. Never raises: an audit failure must not break a login."""
    try:
        ip = None
        agent = ""
        if request is not None:
            req_user = getattr(request, "user", None)
            if user is None and req_user is not None and req_user.is_authenticated:
                user = req_user
            if school is None:
                school = getattr(request, "school", None)
            ip = get_client_ip(request)
            agent = request.META.get("HTTP_USER_AGENT", "")[:255]
        if user is not None:
            username = username or user.get_username()
            if school is None:
                school = user.school
        return AuditLog.objects.create(
            school=school,
            user=user,
            username=username[:150],
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id != "" else "",
            message=message[:500],
            ip_address=ip,
            user_agent=agent,
            metadata=metadata or {},
        )
    except Exception:
        logger.exception("Failed to write audit log entry for action %s", action)
        return None