import os
from django.urls import reverse
from apps.core import reveal as reveal_helpers
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.accounts.models import Role
from apps.attendance import services as attendance_services
from apps.audit.services import log as audit_log
from apps.core import uploads
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms_staff import (
    DocumentForm, FamilyForm, PersonalForm, QualificationForm, SeparateForm, StaffProfileForm,
)
from .models import (
    LeaveRequest, StaffDocument, StaffFamilyMember, StaffPersonal, StaffProfile,
    StaffQualification,
)

LR = LeaveRequest.Status
MAX_DOCUMENTS = 30
STATUS_CHOICES = [
    ("active", "Currently employed"), ("on_leave", "On leave today"),
    ("left", "Left / separated"), ("all", "All"),
]


def _flash(request, exc):
    for error in exc.errors:
        messages.error(request, error)


def _profile(user_pk):
    return get_object_or_404(StaffProfile.objects.select_related("user", "school"), user_id=user_pk)


def _file_response(handle, content_type):
    response = FileResponse(handle, content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


# ------------------------------------------------------------------- list ---
@erp_permission_required("hr.view")
def staff_list(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    status = request.GET.get("status", "active")
    if status not in dict(STATUS_CHOICES):
        status = "active"
    role_code = request.GET.get("role", "").strip()
    today = attendance_services.local_today(school)

    profiles = {
        p.user_id: p for p in
        StaffProfile.all_objects.filter(school=school).select_related("user__role")
    }
    on_leave = set(
        LeaveRequest.all_objects.filter(
            school=school, status=LR.APPROVED, start_date__lte=today, end_date__gte=today
        ).values_list("user_id", flat=True)
    )
    rows = []
    if status in ("active", "on_leave", "all"):
        for user in attendance_services.staff_queryset(school).select_related("role"):
            profile = profiles.get(user.pk)
            if profile is not None and not profile.is_active:
                continue
            if status == "on_leave" and user.pk not in on_leave:
                continue
            rows.append({"user": user, "profile": profile, "on_leave": user.pk in on_leave})
    if status in ("left", "all"):
        for profile in profiles.values():
            if not profile.is_active:
                rows.append({"user": profile.user, "profile": profile, "on_leave": False})
    if role_code:
        rows = [r for r in rows if r["user"].role and r["user"].role.code == role_code]
    rows.sort(key=lambda r: (r["user"].first_name.lower(), r["user"].username.lower()))

    can_manage = request.user.has_erp_perm("hr.manage")
    return render(request, "hr/staff_list.html", {
        "rows": rows, "can_manage": can_manage,
        "can_personal": request.user.has_erp_perm("hr.view_personal"),
        "show_salary": can_manage or request.user.has_erp_perm("hr.payroll"),
        "status": status, "status_choices": STATUS_CHOICES, "selected_role": role_code,
        "roles": Role.all_objects.filter(school=school).exclude(code__in=["parent", "student"]),
    })


# ---------------------------------------------------------------- profile ---
@erp_permission_required("hr.manage")
def profile_edit(request, user_pk):
    school = require_school(request)
    if school is None:
        return redirect("hr:staff_list")
    user = get_object_or_404(attendance_services.staff_queryset(school), pk=user_pk)
    profile = StaffProfile.all_objects.filter(user=user).first()
    old_photo = profile.photo.name if profile and profile.photo else ""
    form = StaffProfileForm(request.POST or None, request.FILES or None,
                            instance=profile, school=school)
    if request.method == "POST" and form.is_valid():
        try:
            if profile is None:
                services.check_staff_capacity(school)
        except services.HRError as exc:
            form.add_error(None, str(exc))
        else:
            obj = form.save(commit=False)
            obj.school = school
            obj.user = user
            obj.save()
            if old_photo and old_photo != (obj.photo.name or ""):
                obj.photo.storage.delete(old_photo)
            audit_log("STAFF_PROFILE_SAVED", request=request, school=school, object_type="User",
                      object_id=user.pk, message=f"Staff profile of {user.username} saved")
            messages.success(request, "Staff profile saved.")
            return redirect("hr:staff_list")
    return render(request, "hr/profile_form.html", {
        "form": form, "target": user, "profile": profile,
        "title": f"Staff profile: {user.get_full_name() or user.username}",
    })


@erp_permission_required("hr.view")
def staff_photo(request, user_pk):
    profile = _profile(user_pk)
    if not profile.photo:
        raise Http404
    content_type = uploads.CONTENT_TYPES.get(os.path.splitext(profile.photo.name)[1].lower())
    if content_type is None:
        raise Http404
    try:
        handle = profile.photo.storage.open(profile.photo.name, "rb")
    except OSError:
        raise Http404
    return _file_response(handle, content_type)


# ----------------------------------------------------------------- detail ---
@erp_permission_required("hr.view_personal")
def staff_detail(request, user_pk):
    profile = _profile(user_pk)
    return render(request, "hr/staff_detail.html", {
        "profile": profile, "target": profile.user,
        "personal": StaffPersonal.all_objects.filter(profile=profile).first(),
        "qualifications": StaffQualification.all_objects.filter(profile=profile),
        "family": StaffFamilyMember.all_objects.filter(profile=profile),
        "documents": StaffDocument.all_objects.filter(profile=profile).select_related("uploaded_by"),
        "can_manage": request.user.has_erp_perm("hr.manage"),
        "qual_form": QualificationForm(), "family_form": FamilyForm(), "doc_form": DocumentForm(),
        "can_reveal": request.user.has_erp_perm("hr.reveal_ids"),
    })

@erp_permission_required("hr.reveal_ids")
@require_POST
def staff_reveal(request, user_pk, which):
    if which not in reveal_helpers.ID_FIELDS:
        raise Http404
    label, field = reveal_helpers.ID_FIELDS[which]
    profile = _profile(user_pk)
    personal = get_object_or_404(StaffPersonal.objects, profile=profile)
    owner = profile.user.get_full_name() or profile.user.username
    back = reverse("hr:staff_detail", args=[profile.user_id])
    value, error = reveal_helpers.reveal_value(request, getattr(personal, field))
    if value is None:
        audit_log("ID_REVEAL_DENIED", request=request, school=profile.school, object_type="User",
                  object_id=profile.user_id, message=f"{label} of {owner}: {error}")
        messages.error(request, error)
        return redirect(back)
    audit_log("ID_REVEALED", request=request, school=profile.school, object_type="User",
              object_id=profile.user_id, message=f"{label} of {owner} revealed")
    return reveal_helpers.reveal_page(request, label=label, owner=owner, value=value,
                                      which=which, back_url=back)
    
@erp_permission_required("hr.manage")
def personal_edit(request, user_pk):
    profile = _profile(user_pk)
    personal = (
        StaffPersonal.all_objects.filter(profile=profile).first()
        or StaffPersonal(school=profile.school, profile=profile)
    )
    form = PersonalForm(request.POST or None, instance=personal)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = profile.school
        obj.profile = profile
        services.apply_secrets(
            obj, aadhaar=form.cleaned_data["aadhaar"], pan=form.cleaned_data["pan"],
            account=form.cleaned_data["bank_account"], clear=form.clear_set(),
        )
        obj.save()
        audit_log("STAFF_PERSONAL_SAVED", request=request, school=profile.school,
                  object_type="User", object_id=profile.user_id,
                  message=f"Personal details of {profile.user.username} saved")
        messages.success(request, "Personal details saved.")
        return redirect("hr:staff_detail", user_pk=profile.user_id)
    return render(request, "hr/form.html", {
        "form": form, "title": f"Personal details: {profile.user.get_full_name() or profile.user.username}",
        "cancel_href": f"/hr/staff/{profile.user_id}/",
    })


# ------------------------------------------------- qualifications / family ---
@erp_permission_required("hr.manage")
@require_POST
def qualification_add(request, user_pk):
    profile = _profile(user_pk)
    form = QualificationForm(request.POST)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = profile.school
        obj.profile = profile
        obj.save()
        messages.success(request, "Added.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:staff_detail", user_pk=profile.user_id)


@erp_permission_required("hr.manage")
@require_POST
def qualification_delete(request, pk):
    obj = get_object_or_404(StaffQualification.objects.select_related("profile"), pk=pk)
    user_pk = obj.profile.user_id
    obj.delete()
    messages.success(request, "Removed.")
    return redirect("hr:staff_detail", user_pk=user_pk)


@erp_permission_required("hr.manage")
@require_POST
def family_add(request, user_pk):
    profile = _profile(user_pk)
    form = FamilyForm(request.POST)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = profile.school
        obj.profile = profile
        obj.save()
        messages.success(request, "Added.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:staff_detail", user_pk=profile.user_id)


@erp_permission_required("hr.manage")
@require_POST
def family_delete(request, pk):
    obj = get_object_or_404(StaffFamilyMember.objects.select_related("profile"), pk=pk)
    user_pk = obj.profile.user_id
    obj.delete()
    messages.success(request, "Removed.")
    return redirect("hr:staff_detail", user_pk=user_pk)


# -------------------------------------------------------------- documents ---
@erp_permission_required("hr.manage")
@require_POST
def document_upload(request, user_pk):
    profile = _profile(user_pk)
    if StaffDocument.all_objects.filter(profile=profile).count() >= MAX_DOCUMENTS:
        messages.error(request, f"At most {MAX_DOCUMENTS} documents per person.")
        return redirect("hr:staff_detail", user_pk=profile.user_id)
    form = DocumentForm(request.POST, request.FILES)
    if form.is_valid():
        upload = form.cleaned_data["file"]
        doc = StaffDocument(
            school=profile.school, profile=profile, doc_type=form.cleaned_data["doc_type"],
            title=form.cleaned_data["title"], file=upload,
            original_name=os.path.basename(upload.name)[:150],
            content_type=form.content_type, size=upload.size, uploaded_by=request.user,
        )
        doc.save()
        audit_log("STAFF_DOCUMENT_UPLOADED", request=request, school=profile.school,
                  object_type="StaffDocument", object_id=doc.pk,
                  message=f"Document '{doc.title}' uploaded for {profile.user.username}")
        messages.success(request, "Document uploaded.")
    else:
        flash_form_errors(request, form)
    return redirect("hr:staff_detail", user_pk=profile.user_id)


@erp_permission_required("hr.view_personal")
def document_file(request, pk):
    doc = get_object_or_404(StaffDocument.objects.select_related("profile__user", "school"), pk=pk)
    try:
        handle = doc.file.storage.open(doc.file.name, "rb")
    except OSError:
        raise Http404
    audit_log("STAFF_DOCUMENT_VIEWED", request=request, school=doc.school,
              object_type="StaffDocument", object_id=doc.pk,
              message=f"Document '{doc.title}' of {doc.profile.user.username} opened")
    return _file_response(handle, doc.content_type)


@erp_permission_required("hr.manage")
@require_POST
def document_delete(request, pk):
    doc = get_object_or_404(StaffDocument.objects.select_related("profile__user", "school"), pk=pk)
    user_pk, title, school = doc.profile.user_id, doc.title, doc.school
    doc.file.storage.delete(doc.file.name)
    doc.delete()
    audit_log("STAFF_DOCUMENT_DELETED", request=request, school=school,
              object_type="StaffDocument", object_id=pk, message=f"Document '{title}' deleted")
    messages.success(request, "Document deleted.")
    return redirect("hr:staff_detail", user_pk=user_pk)


# ------------------------------------------------------------- separation ---
@erp_permission_required("hr.manage")
def staff_separate(request, user_pk):
    profile = _profile(user_pk)
    form = SeparateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.separate_staff(
                profile, status=d["status"], left_on=d["left_on"], reason=d["reason"], by=request.user)
        except services.HRError as exc:
            for error in exc.errors:
                form.add_error(None, error)
        else:
            audit_log("STAFF_SEPARATED", request=request, school=profile.school,
                      object_type="User", object_id=profile.user_id,
                      message=f"{profile.user.username} separated ({d['status']}) on {d['left_on']}: {d['reason']}")
            messages.success(request, "Staff member separated. Their login is disabled.")
            return redirect("hr:staff_list")
    return render(request, "hr/form.html", {
        "form": form, "title": f"Separate {profile.user.get_full_name() or profile.user.username}",
        "submit_label": "Separate", "cancel_href": "/hr/staff/",
        "note": "This disables the login and stops payroll after the last working day. Records are kept.",
    })


@erp_permission_required("hr.manage")
@require_POST
def staff_reinstate(request, user_pk):
    profile = _profile(user_pk)
    try:
        services.reinstate_staff(profile)
    except services.HRError as exc:
        _flash(request, exc)
    else:
        audit_log("STAFF_REINSTATED", request=request, school=profile.school,
                  object_type="User", object_id=profile.user_id,
                  message=f"{profile.user.username} reinstated")
        messages.success(request, "Staff member reinstated and login re-enabled.")
    return redirect("hr:staff_list")