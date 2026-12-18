import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core import reveal as reveal_helpers, uploads
from apps.core.http import flash_form_errors, private_file_response
from apps.hr.services import apply_secrets

from .forms_records import DocumentForm, GuardianPersonalForm, StudentPersonalForm
from .models import (
    Guardian, GuardianDocument, GuardianPersonal, Student, StudentDocument, StudentGuardian,
    StudentPersonal,
)

MAX_DOCUMENTS = 30
DOC_MODELS = {"student": StudentDocument, "guardian": GuardianDocument}
STUDENT_ID_FIELDS = ("aadhaar", "pan")


def _serve(field):
    if not field:
        raise Http404
    content_type = uploads.CONTENT_TYPES.get(os.path.splitext(field.name)[1].lower())
    if content_type is None:
        raise Http404
    try:
        handle = field.storage.open(field.name, "rb")
    except OSError:
        raise Http404
    return private_file_response(handle, content_type)


def _back_url(guardian, raw):
    raw = (raw or "").strip()
    if raw.isdigit() and StudentGuardian.objects.filter(guardian=guardian, student_id=int(raw)).exists():
        return reverse("students:records", args=[int(raw)])
    return reverse("students:list")


# ----------------------------------------------------------------- photos ---
@login_required
def student_photo(request, pk):
    student = get_object_or_404(Student.objects.all(), pk=pk)
    user = request.user
    if not user.has_erp_perm("students.view"):
        if not user.has_erp_perm("portal.view_children"):
            raise PermissionDenied
        if not student.guardian_links.filter(guardian__user=user).exists():
            raise Http404
    return _serve(student.photo)


@erp_permission_required("students.view_personal")
def guardian_photo(request, pk):
    personal = get_object_or_404(GuardianPersonal.objects.all(), guardian_id=pk)
    return _serve(personal.photo)


# ---------------------------------------------------------------- records ---
@erp_permission_required("students.view_personal")
def student_records(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    guardians = []
    for link in student.guardian_links.select_related("guardian"):
        g = link.guardian
        guardians.append({
            "link": link, "guardian": g,
            "personal": GuardianPersonal.all_objects.filter(guardian=g).first(),
            "documents": GuardianDocument.all_objects.filter(guardian=g),
        })
    return render(request, "students/records.html", {
        "student": student,
        "personal": StudentPersonal.all_objects.filter(student=student).first(),
        "documents": StudentDocument.all_objects.filter(student=student),
        "guardians": guardians,
        "can_manage": request.user.has_erp_perm("students.manage"),
        "can_reveal": request.user.has_erp_perm("students.reveal_ids"),
        "student_doc_form": DocumentForm(choices=StudentDocument.DocType.choices),
        "guardian_doc_form": DocumentForm(choices=GuardianDocument.DocType.choices),
    })


@erp_permission_required("students.manage")
def student_personal_edit(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    personal = (
        StudentPersonal.all_objects.filter(student=student).first()
        or StudentPersonal(school=student.school, student=student)
    )
    form = StudentPersonalForm(request.POST or None, instance=personal)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = student.school
        obj.student = student
        apply_secrets(obj, aadhaar=form.cleaned_data["aadhaar"], pan=form.cleaned_data["pan"],
                      clear=form.clear_set())
        obj.save()
        audit_log("STUDENT_PERSONAL_SAVED", request=request, school=student.school,
                  object_type="Student", object_id=student.pk,
                  message=f"Personal records of '{student.full_name}' saved")
        messages.success(request, "Saved.")
        return redirect("students:records", pk=student.pk)
    return render(request, "students/record_form.html", {
        "form": form, "title": f"Personal details: {student.full_name}",
        "cancel_href": reverse("students:records", args=[student.pk]),
    })


@erp_permission_required("students.manage")
def guardian_details_edit(request, pk):
    guardian = get_object_or_404(Guardian.objects.select_related("school"), pk=pk)
    personal = (
        GuardianPersonal.all_objects.filter(guardian=guardian).first()
        or GuardianPersonal(school=guardian.school, guardian=guardian)
    )
    old_photo = personal.photo.name if personal.pk and personal.photo else ""
    student_raw = request.GET.get("student") or request.POST.get("student", "")
    back = _back_url(guardian, student_raw)
    form = GuardianPersonalForm(request.POST or None, request.FILES or None,
                                instance=personal, guardian=guardian)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        obj = form.save(commit=False)
        obj.school = guardian.school
        obj.guardian = guardian
        guardian.name, guardian.email, guardian.occupation = d["name"], d["email"], d["occupation"]
        guardian.save(update_fields=["name", "email", "occupation", "updated_at"])
        apply_secrets(obj, aadhaar=d["aadhaar"], pan=d["pan"], clear=form.clear_set())
        obj.save()
        if old_photo and old_photo != (obj.photo.name or ""):
            obj.photo.storage.delete(old_photo)
        audit_log("GUARDIAN_DETAILS_SAVED", request=request, school=guardian.school,
                  object_type="Guardian", object_id=guardian.pk,
                  message=f"Details of guardian '{guardian.name}' saved")
        messages.success(request, "Saved.")
        return redirect(back)
    return render(request, "students/record_form.html", {
        "form": form, "title": f"Guardian: {guardian.name}", "cancel_href": back,
        "student_param": student_raw,
        "note": "The phone number links siblings and cannot be changed here.",
    })


# -------------------------------------------------------------- documents ---
def _save_upload(request, *, model, owner_field, owner, school, owner_label):
    if model.all_objects.filter(**{owner_field: owner}).count() >= MAX_DOCUMENTS:
        messages.error(request, f"At most {MAX_DOCUMENTS} documents per person.")
        return
    form = DocumentForm(request.POST, request.FILES, choices=model.DocType.choices)
    if not form.is_valid():
        flash_form_errors(request, form)
        return
    upload = form.cleaned_data["file"]
    doc = model(
        school=school, doc_type=form.cleaned_data["doc_type"], title=form.cleaned_data["title"],
        file=upload, original_name=os.path.basename(upload.name)[:150],
        content_type=form.content_type, size=upload.size, uploaded_by=request.user,
        **{owner_field: owner},
    )
    doc.save()
    audit_log("PERSON_DOCUMENT_UPLOADED", request=request, school=school,
              object_type=model.__name__, object_id=doc.pk,
              message=f"Document '{doc.title}' uploaded for {owner_label}")
    messages.success(request, "Document uploaded.")


@erp_permission_required("students.manage")
@require_POST
def student_document_upload(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    _save_upload(request, model=StudentDocument, owner_field="student", owner=student,
                 school=student.school, owner_label=student.full_name)
    return redirect("students:records", pk=student.pk)


@erp_permission_required("students.manage")
@require_POST
def guardian_document_upload(request, pk):
    guardian = get_object_or_404(Guardian.objects.select_related("school"), pk=pk)
    _save_upload(request, model=GuardianDocument, owner_field="guardian", owner=guardian,
                 school=guardian.school, owner_label=guardian.name)
    return redirect(_back_url(guardian, request.POST.get("student")))


def _document(kind, pk):
    model = DOC_MODELS.get(kind)
    if model is None:
        raise Http404
    return get_object_or_404(model.objects.select_related("school"), pk=pk)


@erp_permission_required("students.view_personal")
def document_file(request, kind, pk):
    doc = _document(kind, pk)
    try:
        handle = doc.file.storage.open(doc.file.name, "rb")
    except OSError:
        raise Http404
    audit_log("PERSON_DOCUMENT_VIEWED", request=request, school=doc.school,
              object_type=type(doc).__name__, object_id=doc.pk,
              message=f"Document '{doc.title}' opened")
    return private_file_response(handle, doc.content_type)


@erp_permission_required("students.manage")
@require_POST
def document_delete(request, kind, pk):
    doc = _document(kind, pk)
    title, school = doc.title, doc.school
    if kind == "student":
        back = reverse("students:records", args=[doc.student_id])
    else:
        back = _back_url(doc.guardian, request.POST.get("student"))
    doc.file.storage.delete(doc.file.name)
    doc.delete()
    audit_log("PERSON_DOCUMENT_DELETED", request=request, school=school,
              object_type=type(doc).__name__, object_id=pk, message=f"Document '{title}' deleted")
    messages.success(request, "Document deleted.")
    return redirect(back)


# ----------------------------------------------------------------- reveal ---
@erp_permission_required("students.reveal_ids")
@require_POST
def reveal(request, kind, pk, which):
    if which not in STUDENT_ID_FIELDS:
        raise Http404
    label, field = reveal_helpers.ID_FIELDS[which]
    if kind == "student":
        record = get_object_or_404(StudentPersonal.objects.select_related("student", "school"), student_id=pk)
        owner = record.student.full_name
        back = reverse("students:records", args=[record.student_id])
    elif kind == "guardian":
        record = get_object_or_404(GuardianPersonal.objects.select_related("guardian", "school"), guardian_id=pk)
        owner = record.guardian.name
        back = _back_url(record.guardian, request.POST.get("student"))
    else:
        raise Http404
    value, error = reveal_helpers.reveal_value(request, getattr(record, field))
    if value is None:
        audit_log("ID_REVEAL_DENIED", request=request, school=record.school, object_type=kind,
                  object_id=pk, message=f"{label} of {owner}: {error}")
        messages.error(request, error)
        return redirect(back)
    audit_log("ID_REVEALED", request=request, school=record.school, object_type=kind,
              object_id=pk, message=f"{label} of {owner} revealed")
    return reveal_helpers.reveal_page(request, label=label, owner=owner, value=value,
                                      which=which, back_url=back)