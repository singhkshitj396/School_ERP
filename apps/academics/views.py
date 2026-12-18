from django.contrib import messages
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school
from apps.tenants.models import AcademicSession

from .forms import AcademicSessionForm, SchoolClassForm, SectionForm
from .models import SchoolClass, Section


@erp_permission_required("academics.view")
def class_list(request):
    classes = SchoolClass.objects.select_related("school").prefetch_related("sections")
    return render(request, "academics/class_list.html", {"classes": classes})


@erp_permission_required("academics.manage")
@require_POST
def class_create(request):
    school = require_school(request)
    if school is None:
        return redirect("academics:class_list")
    form = SchoolClassForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("CLASS_CREATED", request=request, school=school,
                  object_type="SchoolClass", object_id=obj.pk, message=f"Class '{obj.name}' created")
        messages.success(request, "Class created.")
    else:
        flash_form_errors(request, form)
    return redirect("academics:class_list")


@erp_permission_required("academics.manage")
@require_POST
def class_delete(request, pk):
    obj = get_object_or_404(SchoolClass, pk=pk)
    name, school = obj.name, obj.school
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, "This class is used by students or applications and cannot be deleted.")
    else:
        audit_log("CLASS_DELETED", request=request, school=school,
                  object_type="SchoolClass", object_id=pk, message=f"Class '{name}' deleted")
        messages.success(request, "Class deleted.")
    return redirect("academics:class_list")


@erp_permission_required("academics.manage")
@require_POST
def section_create(request):
    school = require_school(request)
    if school is None:
        return redirect("academics:class_list")
    form = SectionForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("SECTION_CREATED", request=request, school=school,
                  object_type="Section", object_id=obj.pk, message=f"Section '{obj}' created")
        messages.success(request, "Section created.")
    else:
        flash_form_errors(request, form)
    return redirect("academics:class_list")


@erp_permission_required("academics.manage")
@require_POST
def section_delete(request, pk):
    obj = get_object_or_404(Section.objects.select_related("school_class"), pk=pk)
    label, school = str(obj), obj.school
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, "This section is used by students and cannot be deleted.")
    else:
        audit_log("SECTION_DELETED", request=request, school=school,
                  object_type="Section", object_id=pk, message=f"Section '{label}' deleted")
        messages.success(request, "Section deleted.")
    return redirect("academics:class_list")


@erp_permission_required("academics.view")
def session_list(request):
    sessions = AcademicSession.objects.select_related("school")
    return render(request, "academics/session_list.html", {"sessions": sessions})


@erp_permission_required("academics.manage")
def session_create(request):
    school = require_school(request)
    if school is None:
        return redirect("academics:session_list")
    form = AcademicSessionForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("SESSION_CREATED", request=request, school=school,
                  object_type="AcademicSession", object_id=obj.pk,
                  message=f"Session '{obj.name}' created")
        messages.success(request, "Session created.")
        return redirect("academics:session_list")
    return render(request, "form_page.html", {
        "form": form, "title": "New academic session",
        "cancel_url": "academics:session_list",
    })


@erp_permission_required("academics.manage")
@require_POST
def session_set_current(request, pk):
    obj = get_object_or_404(AcademicSession, pk=pk)
    obj.is_current = True
    obj.save()
    audit_log("SESSION_SET_CURRENT", request=request, school=obj.school,
              object_type="AcademicSession", object_id=obj.pk,
              message=f"Session '{obj.name}' set as current")
    messages.success(request, f"{obj.name} is now the current session.")
    return redirect("academics:session_list")