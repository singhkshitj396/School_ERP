# from django.contrib.auth.decorators import login_required
# from django.core.exceptions import PermissionDenied
# from django.shortcuts import redirect, render
# from django.views.decorators.http import require_POST

# from apps.tenants.middleware import SESSION_KEY
# from apps.tenants.models import School

# from . import widgets


# @login_required
# def home(request):
#     school = request.school
#     context = {"school": school, "platform_view": False}

#     if request.user.is_superuser and school is None:
#         context["platform_view"] = True
#         context["schools"] = School.objects.select_related("plan").order_by("name")
#     elif school is not None:
#         context["session"] = school.current_session
#         context.update(widgets.build(request, school))
#     return render(request, "dashboard/home.html", context)


# @login_required
# @require_POST
# def switch_school(request):
#     if not request.user.is_superuser:
#         raise PermissionDenied
#     school_id = request.POST.get("school_id", "").strip()
#     if school_id and School.objects.filter(pk=school_id, is_active=True).exists():
#         request.session[SESSION_KEY] = int(school_id)
#     else:
#         request.session.pop(SESSION_KEY, None)
#     return redirect("dashboard:home")
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.licensing import services as licensing_services
from apps.tenants.middleware import SESSION_KEY
from apps.tenants.models import School

from . import widgets


@login_required
def home(request):
    school = request.school
    context = {"school": school, "platform_view": False}

    if request.user.is_superuser and school is None:
        context["platform_view"] = True
        context["schools"] = School.objects.select_related("plan").order_by("name")
        context["license_stats"] = licensing_services.stats()
        context["renewals"] = licensing_services.renewals_due()
    elif school is not None:
        context["session"] = school.current_session
        context["can_renew"] = request.user.has_erp_perm("settings.manage")
        context["renewal_banner"] = (
            licensing_services.renewal_banner(school) if context["can_renew"] else "")
        context.update(widgets.build(request, school))
    return render(request, "dashboard/home.html", context)


@login_required
@require_POST
def switch_school(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    school_id = request.POST.get("school_id", "").strip()
    if school_id and School.objects.filter(pk=school_id, is_active=True).exists():
        request.session[SESSION_KEY] = int(school_id)
    else:
        request.session.pop(SESSION_KEY, None)
    return redirect("dashboard:home")