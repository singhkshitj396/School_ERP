from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms_timetable import AssignmentForm, PeriodForm, SubjectForm
from .models import GRID_DAYS, Period, Section, Subject, SubjectAssignment, TimetableEntry


def _flash_errors(request, exc):
    for error in exc.errors:
        messages.error(request, error)


# ---------------------------------------------------------------- subjects ---
@erp_permission_required("academics.view")
def subject_list(request):
    return render(request, "academics/subject_list.html", {
        "subjects": Subject.objects.select_related("school"),
    })


@erp_permission_required("academics.manage")
@require_POST
def subject_create(request):
    school = require_school(request)
    if school is None:
        return redirect("academics:subject_list")
    form = SubjectForm(request.POST, school=school)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("SUBJECT_CREATED", request=request, school=school, object_type="Subject",
                  object_id=obj.pk, message=f"Subject '{obj.name}' created")
        messages.success(request, "Subject created.")
    else:
        flash_form_errors(request, form)
    return redirect("academics:subject_list")


@erp_permission_required("academics.manage")
@require_POST
def subject_delete(request, pk):
    obj = get_object_or_404(Subject, pk=pk)
    name, school = obj.name, obj.school
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, "This subject is assigned to a section. Remove those assignments first.")
    else:
        audit_log("SUBJECT_DELETED", request=request, school=school, object_type="Subject",
                  object_id=pk, message=f"Subject '{name}' deleted")
        messages.success(request, "Subject deleted.")
    return redirect("academics:subject_list")


# ------------------------------------------------------------------ periods ---
@erp_permission_required("academics.view")
def period_list(request):
    return render(request, "academics/period_list.html", {
        "periods": Period.objects.select_related("school"),
    })


@erp_permission_required("academics.manage")
def period_create(request):
    school = require_school(request)
    if school is None:
        return redirect("academics:period_list")
    form = PeriodForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("PERIOD_CREATED", request=request, school=school, object_type="Period",
                  object_id=obj.pk, message=f"Period '{obj.name}' created")
        messages.success(request, "Period created.")
        return redirect("academics:period_list")
    return render(request, "form_page.html", {
        "form": form, "title": "New period", "cancel_url": "academics:period_list",
    })


@erp_permission_required("academics.manage")
@require_POST
def period_delete(request, pk):
    obj = get_object_or_404(Period, pk=pk)
    name, school = obj.name, obj.school
    obj.delete()  # timetable entries in this period are removed with it
    audit_log("PERIOD_DELETED", request=request, school=school, object_type="Period",
              object_id=pk, message=f"Period '{name}' deleted")
    messages.success(request, "Period deleted.")
    return redirect("academics:period_list")


# --------------------------------------------------------------- timetable ---
@erp_permission_required("academics.view")
def timetable_home(request):
    sections = Section.objects.select_related("school_class", "school")
    return render(request, "academics/timetable_home.html", {"sections": sections})


@erp_permission_required("academics.view")
def section_subjects(request, section_pk):
    section = get_object_or_404(
        Section.objects.select_related("school_class", "school"), pk=section_pk
    )
    context = {
        "section": section,
        "assignments": SubjectAssignment.all_objects.filter(section=section)
        .select_related("subject", "teacher").order_by("subject__name"),
    }
    if request.user.has_erp_perm("academics.manage"):
        context["form"] = AssignmentForm(school=section.school, section=section)
        context["teachers"] = services.teacher_queryset(section.school)
    return render(request, "academics/section_subjects.html", context)


@erp_permission_required("academics.manage")
@require_POST
def assignment_create(request, section_pk):
    section = get_object_or_404(
        Section.objects.select_related("school_class", "school"), pk=section_pk
    )
    form = AssignmentForm(request.POST, school=section.school, section=section)
    if form.is_valid():
        obj = SubjectAssignment(
            school=section.school, section=section,
            subject=form.cleaned_data["subject"], teacher=form.cleaned_data["teacher"],
        )
        obj.save()
        audit_log("SUBJECT_ASSIGNED", request=request, school=section.school,
                  object_type="SubjectAssignment", object_id=obj.pk,
                  message=f"{obj.subject.name} assigned to {section}")
        messages.success(request, "Subject assigned.")
    else:
        flash_form_errors(request, form)
    return redirect("academics:section_subjects", section_pk=section.pk)


@erp_permission_required("academics.manage")
@require_POST
def assignment_teacher(request, pk):
    assignment = get_object_or_404(
        SubjectAssignment.objects.select_related("section__school_class", "subject", "school"), pk=pk
    )
    raw = request.POST.get("teacher", "").strip()
    teacher = None
    if raw:
        if not raw.isdigit():
            messages.error(request, "Invalid teacher.")
            return redirect("academics:section_subjects", section_pk=assignment.section_id)
        teacher = services.teacher_queryset(assignment.school).filter(pk=int(raw)).first()
        if teacher is None:
            messages.error(request, "Invalid teacher.")
            return redirect("academics:section_subjects", section_pk=assignment.section_id)
    try:
        services.set_assignment_teacher(assignment, teacher)
    except services.TimetableError as exc:
        _flash_errors(request, exc)
    else:
        audit_log("ASSIGNMENT_TEACHER_CHANGED", request=request, school=assignment.school,
                  object_type="SubjectAssignment", object_id=assignment.pk,
                  message=f"Teacher of {assignment} set to "
                          f"{services.teacher_label(teacher) if teacher else 'none'}")
        messages.success(request, "Teacher updated.")
    return redirect("academics:section_subjects", section_pk=assignment.section_id)


@erp_permission_required("academics.manage")
@require_POST
def assignment_delete(request, pk):
    assignment = get_object_or_404(
        SubjectAssignment.objects.select_related("section__school_class", "subject", "school"), pk=pk
    )
    section_pk, label, school = assignment.section_id, str(assignment), assignment.school
    assignment.delete()  # its timetable entries are removed with it
    audit_log("ASSIGNMENT_DELETED", request=request, school=school,
              object_type="SubjectAssignment", object_id=pk, message=f"{label} removed")
    messages.success(request, "Assignment removed (including its timetable slots).")
    return redirect("academics:section_subjects", section_pk=section_pk)


@erp_permission_required("academics.view")
def section_timetable(request, section_pk):
    section = get_object_or_404(
        Section.objects.select_related("school_class", "school"), pk=section_pk
    )
    periods = list(Period.all_objects.filter(school=section.school).order_by("order"))
    entries = TimetableEntry.all_objects.filter(
        school=section.school, section=section
    ).select_related("assignment__subject", "assignment__teacher")
    can_edit = request.user.has_erp_perm("academics.manage")
    context = {
        "section": section, "days": GRID_DAYS, "can_edit": can_edit,
        "periods": periods, "rows": services.build_grid(periods, entries),
    }
    if can_edit:
        context["assignments"] = SubjectAssignment.all_objects.filter(
            section=section
        ).select_related("subject", "teacher").order_by("subject__name")
    return render(request, "academics/section_timetable.html", context)


@erp_permission_required("academics.manage")
@require_POST
def section_timetable_save(request, section_pk):
    section = get_object_or_404(
        Section.objects.select_related("school_class", "school"), pk=section_pk
    )
    assignment_map = {
        a.pk: a for a in SubjectAssignment.all_objects.filter(section=section)
        .select_related("teacher", "subject")
    }
    cells = {}
    for period in Period.all_objects.filter(school=section.school, is_break=False):
        for day, _label in GRID_DAYS:
            key = f"cell_{day}_{period.pk}"
            if key not in request.POST:
                continue
            raw = request.POST[key].strip()
            if raw == "":
                cells[(day, period)] = None
            elif raw.isdigit() and int(raw) in assignment_map:
                cells[(day, period)] = assignment_map[int(raw)]
            else:
                messages.error(request, "Invalid subject selection. Nothing was saved.")
                return redirect("academics:section_timetable", section_pk=section.pk)
    try:
        services.save_section_timetable(section, cells)
    except services.TimetableError as exc:
        _flash_errors(request, exc)
        messages.error(request, "Nothing was saved. Fix the problems above and try again.")
    else:
        audit_log("TIMETABLE_SAVED", request=request, school=section.school,
                  object_type="Section", object_id=section.pk,
                  message=f"Timetable of {section} saved")
        messages.success(request, "Timetable saved.")
    return redirect("academics:section_timetable", section_pk=section.pk)


@erp_permission_required("academics.view")
def teacher_timetable(request, pk=None):
    school = request.school
    if school is None:
        messages.error(request, "Select a school first (top bar).")
        return redirect("academics:timetable_home")
    can_manage = request.user.has_erp_perm("academics.manage")
    if pk is None or pk == request.user.pk:
        target = request.user
    else:
        if not can_manage:
            raise PermissionDenied
        target = get_object_or_404(services.teacher_queryset(school), pk=pk)

    periods = list(Period.all_objects.filter(school=school).order_by("order"))
    entries = TimetableEntry.all_objects.filter(
        school=school, assignment__teacher=target
    ).select_related("section__school_class", "assignment__subject")
    context = {
        "target": target, "target_label": services.teacher_label(target),
        "days": GRID_DAYS, "periods": periods,
        "rows": services.build_grid(periods, entries),
    }
    if can_manage:
        context["teachers"] = services.teacher_queryset(school)
    return render(request, "academics/teacher_timetable.html", context)