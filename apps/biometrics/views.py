import json

from django.contrib import messages
from django.db.models import Count, Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from apps.students.models import Student
from apps.accounts.decorators import erp_permission_required
from apps.accounts.models import User
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from . import matching, services
from .models import FaceTemplate, RegisteredDevice

MAX_BODY = 200_000


def _error(detail, status=400):
    return JsonResponse({"result": "error", "detail": detail}, status=status)


# ---------------------------------------------------------------- devices ---
@erp_permission_required("biometrics.view")
def device_list(request):
    return render(request, "biometrics/device_list.html", {
        "devices": RegisteredDevice.objects.select_related("school"),
        "can_manage": request.user.has_erp_perm("biometrics.manage"),
    })


@erp_permission_required("biometrics.manage")
@require_POST
def device_create(request):
    school = require_school(request)
    name = request.POST.get("name", "").strip()[:100]
    if school is None:
        return redirect("biometrics:device_list")
    if not name:
        messages.error(request, "Enter a name for the kiosk.")
        return redirect("biometrics:device_list")
    device, token = services.register_device(school, name, request.user)
    audit_log("KIOSK_REGISTERED", request=request, school=school, object_type="RegisteredDevice",
              object_id=device.pk, message=f"Kiosk '{name}' registered")
    # Rendered directly so the token is never stored in the messages backend.
    return render(request, "biometrics/device_token.html", {"device": device, "token": token})


@erp_permission_required("biometrics.manage")
@require_POST
def device_toggle(request, pk):
    device = get_object_or_404(RegisteredDevice.objects.select_related("school"), pk=pk)
    device.is_active = not device.is_active
    device.save(update_fields=["is_active", "updated_at"])
    audit_log("KIOSK_ACTIVE_CHANGED", request=request, school=device.school,
              object_type="RegisteredDevice", object_id=device.pk,
              message=f"Kiosk '{device.name}' {'enabled' if device.is_active else 'disabled'}")
    messages.success(request, "Kiosk updated.")
    return redirect("biometrics:device_list")


# -------------------------------------------------------------- templates ---
@erp_permission_required("biometrics.view")
def template_list(request):
    rows = (
        FaceTemplate.objects.filter(user__isnull=False).values("user_id", "user__username", "user__first_name", "user__last_name")
        .annotate(count=Count("id"), consent=Max("consent_given_at"), model=Max("model_name"))
        .order_by("user__username")
    )
    return render(request, "biometrics/template_list.html", {
        "rows": rows, "can_manage": request.user.has_erp_perm("biometrics.manage"),
    })


@erp_permission_required("biometrics.manage")
@require_POST
def template_delete(request, user_pk):
    school = require_school(request)
    if school is None:
        return redirect("biometrics:template_list")
    user = get_object_or_404(User.objects.filter(school=school), pk=user_pk)
    count = services.delete_templates(user)
    audit_log("FACE_TEMPLATES_DELETED", request=request, school=school, object_type="User",
              object_id=user.pk, message=f"{count} face template(s) of {user.username} deleted")
    messages.success(request, "Face data deleted.")
    return redirect("biometrics:template_list")


# @erp_permission_required("biometrics.manage")
# @require_POST
# def enroll_api(request):
#     school = request.school
#     if school is None:
#         return _error("Select a school first.")
#     if len(request.body) > MAX_BODY:
#         return _error("Request too large.")
#     try:
#         payload = json.loads(request.body.decode("utf-8"))
#         user_id = payload.get("user_id")
#         embeddings = payload.get("embeddings")
#         model_name = payload.get("model_name")
#         consent = payload.get("consent")
#     except (ValueError, AttributeError, UnicodeDecodeError):
#         return _error("Invalid request.")
#     if isinstance(user_id, bool) or not isinstance(user_id, int):
#         return _error("Invalid user.")
#     user = User.objects.filter(school=school, pk=user_id).first()
#     if user is None:
#         return _error("User not found in this school.")
#     try:
#         count = services.enroll(user=user, embeddings=embeddings, model_name=model_name,
#                                 consent=consent, recorded_by=request.user)
#     except services.BiometricError as exc:
#         return _error(str(exc))
#     audit_log("FACE_ENROLLED", request=request, school=school, object_type="User",
#               object_id=user.pk, message=f"{count} face template(s) enrolled for {user.username}")
#     return JsonResponse({"result": "ok", "enrolled": count}, status=201)

@erp_permission_required("biometrics.manage")
@require_POST
def enroll_api(request):
    school = request.school
    if school is None:
        return _error("Select a school first.")
    if len(request.body) > MAX_BODY:
        return _error("Request too large.")
    try:
        payload = json.loads(request.body.decode("utf-8"))
        user_id = payload.get("user_id")
        student_id = payload.get("student_id")
        embeddings = payload.get("embeddings")
        model_name = payload.get("model_name")
        consent = payload.get("consent")
        consent_note = payload.get("consent_note", "")
    except (ValueError, AttributeError, UnicodeDecodeError):
        return _error("Invalid request.")
    if (user_id is None) == (student_id is None):
        return _error("Send either user_id or student_id.")
    if student_id is not None:
        if isinstance(student_id, bool) or not isinstance(student_id, int):
            return _error("Invalid student.")
        student = Student.objects.filter(school=school, pk=student_id).first()
        if student is None:
            return _error("Student not found in this school.")
        try:
            count = services.enroll_student(
                student=student, embeddings=embeddings, model_name=model_name, consent=consent,
                consent_note=consent_note if isinstance(consent_note, str) else "", recorded_by=request.user)
        except services.BiometricError as exc:
            return _error(str(exc))
        audit_log("FACE_ENROLLED", request=request, school=school, object_type="Student",
                  object_id=student.pk, message=f"{count} face template(s) enrolled for student {student.admission_no}")
        return JsonResponse({"result": "ok", "enrolled": count}, status=201)
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return _error("Invalid user.")
    user = User.objects.filter(school=school, pk=user_id).first()
    if user is None:
        return _error("User not found in this school.")
    try:
        count = services.enroll(user=user, embeddings=embeddings, model_name=model_name,
                                consent=consent, recorded_by=request.user)
    except services.BiometricError as exc:
        return _error(str(exc))
    audit_log("FACE_ENROLLED", request=request, school=school, object_type="User",
              object_id=user.pk, message=f"{count} face template(s) enrolled for {user.username}")
    return JsonResponse({"result": "ok", "enrolled": count}, status=201)


# ------------------------------------------------------------ kiosk punch ---
# @csrf_exempt
# @require_POST
# def kiosk_punch(request):
#     device = services.authenticate_device(request.META.get("HTTP_X_DEVICE_TOKEN", ""))
#     if device is None:
#         return _error("Invalid device token.", status=401)
#     if len(request.body) > MAX_BODY:
#         return _error("Request too large.")
#     try:
#         payload = json.loads(request.body.decode("utf-8"))
#         probe = matching.validate_vector(payload.get("embedding"))
#     except (ValueError, AttributeError, UnicodeDecodeError):
#         return _error("Invalid embedding.")
#     outcome = services.kiosk_punch(device, probe)
#     if not outcome["matched"]:
#         return JsonResponse({"result": "no_match", "detail": "Face not recognised."})
#     punch, user = outcome["punch"], outcome["user"]
#     result = "rejected" if punch.status == "rejected" else "ok"
#     return JsonResponse({
#         "result": result, "name": user.get_full_name() or user.get_username(),
#         "punch": punch.punch_type, "status": punch.status, "detail": punch.flag_reason,
#     })

@csrf_exempt
@require_POST
def kiosk_punch(request):
    device = services.authenticate_device(request.META.get("HTTP_X_DEVICE_TOKEN", ""))
    if device is None:
        return _error("Invalid device token.", status=401)
    if len(request.body) > MAX_BODY:
        return _error("Request too large.")
    try:
        payload = json.loads(request.body.decode("utf-8"))
        probe = matching.validate_vector(payload.get("embedding"))
    except (ValueError, AttributeError, UnicodeDecodeError):
        return _error("Invalid embedding.")
    outcome = services.kiosk_punch(device, probe)
    if not outcome["matched"]:
        return JsonResponse({"result": "no_match", "detail": "Face not recognised."})
    punch = outcome["punch"]
    if outcome["kind"] == "student":
        name = outcome["student"].first_name          # only a first name is shown on a public screen
    else:
        user = outcome["user"]
        name = user.get_full_name() or user.get_username()
    return JsonResponse({
        "result": "rejected" if punch.status == "rejected" else "ok", "kind": outcome["kind"],
        "name": name, "punch": punch.punch_type, "status": punch.status, "detail": punch.flag_reason,
    })
