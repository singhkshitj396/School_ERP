from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.http import require_school

from . import services
from .forms import GenerateForm, RedeemForm
from .models import License


def superuser_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return login_required(wrapper)


def _list_page(request, form, status=200):
    qs = License.objects.select_related("plan", "school", "redeemed_school")
    state = request.GET.get("status", "")
    if state in License.Status.values:
        qs = qs.filter(status=state)
    else:
        state = ""
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(key_hint__iexact=q) | Q(note__icontains=q) | Q(school__name__icontains=q)
                       | Q(redeemed_school__name__icontains=q))
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "licensing/licenses.html", {
        "page": page, "form": form, "state": state, "q": q, "qs_params": params.urlencode(),
        "statuses": License.Status.choices, "stats": services.stats()}, status=status)


@superuser_required
def licenses(request):
    return _list_page(request, GenerateForm())


@superuser_required
@require_POST
def generate(request):
    form = GenerateForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        try:
            keys = services.generate_licenses(
                plan=d["plan"], duration_days=d["duration_days"], count=d["quantity"], school=d["school"],
                redeem_by=d["redeem_by"], note=d["note"], by=request.user)
        except services.LicenseError as exc:
            form.add_error(None, str(exc))
        else:
            response = render(request, "licensing/generated.html", {"keys": keys})
            response["Cache-Control"] = "no-store"
            return response
    return _list_page(request, form)


@superuser_required
@require_POST
def revoke(request, pk):
    lic = get_object_or_404(License, pk=pk)
    try:
        services.revoke_license(lic, request.POST.get("reason", ""), by=request.user)
    except services.LicenseError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "License revoked. The key can no longer be redeemed.")
    return redirect("licensing:licenses")


def _school_context(school, form):
    return {"school": school, "info": services.subscription_state(school), "form": form,
            "history": License.objects.filter(redeemed_school=school).select_related("plan")
                              .order_by("-redeemed_at")[:20]}


@login_required
def license_page(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    if not request.user.has_erp_perm("settings.manage"):
        raise PermissionDenied
    return render(request, "licensing/license.html", _school_context(school, RedeemForm()))


@login_required
@require_POST
def redeem(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    if not request.user.has_erp_perm("settings.manage"):
        raise PermissionDenied
    form = RedeemForm(request.POST)
    if form.is_valid():
        try:
            result = services.redeem(form.cleaned_data["key"], school, request.user)
        except services.LicenseError as exc:
            form.add_error("key", str(exc))
        else:
            messages.success(request, f"License applied. Your subscription now runs until {result['end']:%d %b %Y}.")
            for warning in result["warnings"]:
                messages.warning(request, warning)
            return redirect("licensing:license")
    return render(request, "licensing/license.html", _school_context(school, form))


@login_required
def expired(request):
    school = request.school
    if school is None:
        return redirect("dashboard:home")
    return render(request, "licensing/expired.html", {
        "school": school, "can_renew": request.user.has_erp_perm("settings.manage")})