from django.core.paginator import Paginator
from django.shortcuts import render

from apps.accounts.decorators import erp_permission_required

from .models import AuditLog


@erp_permission_required("audit.view")
def log_list(request):
    qs = AuditLog.objects.select_related("user", "school")
    if request.school is not None:
        qs = qs.filter(school=request.school)
    elif not request.user.is_superuser:
        qs = qs.none()

    actions = sorted(set(qs.order_by().values_list("action", flat=True).distinct()))
    action = request.GET.get("action", "").strip()
    if action:
        qs = qs.filter(action=action)

    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "audit/log_list.html", {
        "page": page, "actions": actions, "selected_action": action,
    })