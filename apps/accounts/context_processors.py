from .permissions import ALL_PERMISSIONS


def erp_permissions(request):
    """Template use: {% if erp_perms.audit_view %} (dots become underscores)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"erp_perms": {}}
    return {
        "erp_perms": {c.replace(".", "_"): user.has_erp_perm(c) for c in ALL_PERMISSIONS}
    }