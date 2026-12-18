import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, update_session_auth_hash
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import log as audit_log
from integrations.base import NotConfigured

from . import otp_service
from .backends import BACKEND_PATH, find_user
from .decorators import erp_permission_required
from .forms import OTPRequestForm, OTPVerifyForm, PasswordLoginForm, RoleForm, UserForm
from .models import OneTimeCode, Role
from .permissions import ALL_PERMISSIONS, PERMISSION_CATALOG

User = get_user_model()

OTP_SESSION_KEY = "pending_otp"
OTP_SESSION_SECONDS = 600


# ---------------------------------------------------------------- login ---
class PasswordLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = PasswordLoginForm
    redirect_authenticated_user = True


def otp_request(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    form = OTPRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        channel = otp_service.channel_for(identifier)
        try:
            otp_service.check_channel_ready(channel)
        except NotConfigured:
            form.add_error(
                None,
                "OTP by SMS is not configured on this platform. "
                "Use password login or an email OTP.",
            )
        else:
            user = find_user(identifier)
            destination = ""
            if user is not None and user.is_active:
                destination = (
                    user.email if channel == OneTimeCode.CHANNEL_EMAIL else user.phone
                )
            if destination:
                try:
                    otp_service.issue_otp(user, channel)
                    audit_log("OTP_SENT", request=request, user=user,
                              message=f"Login code sent via {channel}")
                except otp_service.OTPRateLimited:
                    audit_log("OTP_RATE_LIMITED", request=request, user=user,
                              message="Login code request throttled")
                except otp_service.OTPDeliveryError:
                    audit_log("OTP_DELIVERY_FAILED", request=request, user=user,
                              message=f"Could not deliver code via {channel}")
                    form.add_error(None, "We could not deliver the code. Please try again later.")
                except NotConfigured:
                    form.add_error(None, "OTP by SMS is not configured on this platform.")
            if not form.errors:
                request.session[OTP_SESSION_KEY] = {
                    "user_id": user.pk if destination else None,
                    "ts": time.time(),
                    "fails": 0,
                }
                messages.info(
                    request,
                    "If an account matches, a code has been sent. "
                    f"It expires in {settings.OTP_EXPIRY_MINUTES} minutes. "
                    f"Wait at least {settings.OTP_RESEND_COOLDOWN_SECONDS} seconds before requesting another.",
                )
                return redirect("accounts:otp_verify")
    return render(request, "accounts/otp_request.html", {"form": form})


def otp_verify(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    pending = request.session.get(OTP_SESSION_KEY)
    if not pending or time.time() - pending.get("ts", 0) > OTP_SESSION_SECONDS:
        request.session.pop(OTP_SESSION_KEY, None)
        messages.error(request, "Please request a new code.")
        return redirect("accounts:otp_request")

    form = OTPVerifyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = None
        if pending.get("user_id"):
            user = User.objects.filter(pk=pending["user_id"], is_active=True).first()
        if user is not None and otp_service.verify_otp(user, form.cleaned_data["code"]):
            request.session.pop(OTP_SESSION_KEY, None)
            login(request, user, backend=BACKEND_PATH)
            audit_log("LOGIN_OTP", request=request, user=user, message="Signed in with OTP")
            return redirect(settings.LOGIN_REDIRECT_URL)

        if user is not None:
            audit_log("OTP_FAILED", request=request, user=user, message="Wrong or expired login code")
        pending["fails"] = pending.get("fails", 0) + 1
        if pending["fails"] >= settings.OTP_MAX_ATTEMPTS:
            request.session.pop(OTP_SESSION_KEY, None)
            messages.error(request, "Too many wrong codes. Please request a new code.")
            return redirect("accounts:otp_request")
        request.session[OTP_SESSION_KEY] = pending
        form.add_error(None, "Invalid or expired code.")
    return render(request, "accounts/otp_verify.html", {"form": form})


# ---------------------------------------------------------------- helpers ---
def _require_school(request):
    if request.school is None:
        messages.error(request, "Select a school first (top bar).")
        return None
    return request.school


# ------------------------------------------------------------------ roles ---
@erp_permission_required("accounts.manage_roles")
def role_list(request):
    roles = Role.objects.select_related("school").order_by("name")
    return render(request, "accounts/role_list.html", {"roles": roles})


@erp_permission_required("accounts.manage_roles")
def role_create(request):
    school = _require_school(request)
    if school is None:
        return redirect("accounts:role_list")
    form = RoleForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        role = Role.all_objects.create(
            school=school, name=form.cleaned_data["name"], code=form.code,
            permissions=[], is_system=False,
        )
        audit_log("ROLE_CREATED", request=request, object_type="Role",
                  object_id=role.pk, message=f"Role '{role.name}' created")
        messages.success(request, "Role created. Now choose its permissions.")
        return redirect("accounts:role_edit", pk=role.pk)
    return render(request, "accounts/role_form.html", {"form": form})


@erp_permission_required("accounts.manage_roles")
def role_edit(request, pk):
    role = get_object_or_404(Role, pk=pk)  # tenant-scoped manager -> other school = 404
    locked = role.code == "school_admin"

    if request.method == "POST":
        if locked:
            messages.error(request, "The School Admin role always has every permission.")
            return redirect("accounts:role_edit", pk=role.pk)
        selected = set(request.POST.getlist("perm"))
        unknown = selected - ALL_PERMISSIONS
        if unknown:
            messages.error(request, "Unknown permission submitted. Nothing was saved.")
            return redirect("accounts:role_edit", pk=role.pk)
        before = set(role.permissions)
        role.permissions = sorted(selected)
        role.save(update_fields=["permissions", "updated_at"])
        audit_log(
            "ROLE_PERMISSIONS_CHANGED", request=request, school=role.school,
            object_type="Role", object_id=role.pk,
            message=f"Permissions of '{role.name}' changed",
            metadata={"added": sorted(selected - before), "removed": sorted(before - selected)},
        )
        messages.success(request, "Permissions saved.")
        return redirect("accounts:role_edit", pk=role.pk)

    current = set(role.permissions)
    groups = [
        (group, [(code, label, locked or code in current) for code, label in items])
        for group, items in PERMISSION_CATALOG.items()
    ]
    return render(request, "accounts/role_edit.html", {"role": role, "groups": groups, "locked": locked})


@erp_permission_required("accounts.manage_roles")
@require_POST
def role_delete(request, pk):
    role = get_object_or_404(Role, pk=pk)
    if role.is_system:
        messages.error(request, "System roles cannot be deleted.")
    elif role.users.exists():
        messages.error(request, "This role is assigned to users. Reassign them first.")
    else:
        name, school = role.name, role.school
        role.delete()
        audit_log("ROLE_DELETED", request=request, school=school,
                  object_type="Role", object_id=pk, message=f"Role '{name}' deleted")
        messages.success(request, "Role deleted.")
    return redirect("accounts:role_list")


# ------------------------------------------------------------------ users ---
@erp_permission_required("accounts.view_users")
def user_list(request):
    qs = User.objects.select_related("role", "school").order_by("username")
    if request.school is not None:
        qs = qs.filter(school=request.school)
    elif not request.user.is_superuser:
        qs = qs.none()
    return render(request, "accounts/user_list.html", {"users": qs})


@erp_permission_required("accounts.manage_users")
def user_create(request):
    school = _require_school(request)
    if school is None:
        return redirect("accounts:user_list")
    form = UserForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        audit_log("USER_CREATED", request=request, school=school, object_type="User",
                  object_id=user.pk, message=f"User '{user.username}' created")
        messages.success(request, "User created.")
        return redirect("accounts:user_list")
    return render(request, "accounts/user_form.html", {"form": form, "title": "New user"})


@erp_permission_required("accounts.manage_users")
def user_edit(request, pk):
    school = _require_school(request)
    if school is None:
        return redirect("accounts:user_list")
    target = get_object_or_404(User.objects.filter(school=school, is_superuser=False), pk=pk)
    editing_self = target.pk == request.user.pk
    form = UserForm(request.POST or None, instance=target, school=school, editing_self=editing_self)
    if request.method == "POST" and form.is_valid():
        password_changed = bool(form.cleaned_data.get("password"))
        user = form.save()
        if editing_self and password_changed:
            update_session_auth_hash(request, user)
        audit_log(
            "USER_UPDATED", request=request, school=school, object_type="User", object_id=user.pk,
            message=f"User '{user.username}' updated" + (" (password reset)" if password_changed else ""),
        )
        messages.success(request, "User saved.")
        return redirect("accounts:user_list")
    return render(request, "accounts/user_form.html", {"form": form, "title": f"Edit {target.username}"})