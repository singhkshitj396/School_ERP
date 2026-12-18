from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.academics.models import Section
from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school
from apps.students.models import Enrollment, Student

from . import services
from .forms import ExamForm, ExamSubjectForm, GradeBandForm
from .models import Exam, ExamSubject, GradeBand, MarkEntry


# -------------------------------------------------------------- grade scale ---
@erp_permission_required("exams.view")
def grade_list(request):
    return render(request, "exams/grade_list.html", {
        "bands": GradeBand.objects.select_related("school"),
    })


@erp_permission_required("exams.manage")
@require_POST
def grade_create(request):
    school = require_school(request)
    if school is None:
        return redirect("exams:grade_list")
    form = GradeBandForm(request.POST, school=school)
    if form.is_valid():
        band = form.save(commit=False)
        band.school = school
        band.save()
        audit_log("GRADE_BAND_CREATED", request=request, school=school, object_type="GradeBand",
                  object_id=band.pk, message=f"Grade {band.grade} (>= {band.min_percent}%) created")
        messages.success(request, "Grade added.")
    else:
        flash_form_errors(request, form)
    return redirect("exams:grade_list")


@erp_permission_required("exams.manage")
@require_POST
def grade_delete(request, pk):
    band = get_object_or_404(GradeBand.objects.select_related("school"), pk=pk)
    label, school = band.grade, band.school
    band.delete()
    audit_log("GRADE_BAND_DELETED", request=request, school=school, object_type="GradeBand",
              object_id=pk, message=f"Grade {label} deleted")
    messages.success(request, "Grade deleted.")
    return redirect("exams:grade_list")


@erp_permission_required("exams.manage")
@require_POST
def grade_defaults(request):
    school = require_school(request)
    if school is None:
        return redirect("exams:grade_list")
    made = services.create_default_bands(school)
    if made:
        audit_log("GRADE_DEFAULTS_LOADED", request=request, school=school,
                  message=f"{made} default grade bands created")
        messages.success(request, f"{made} default grades created.")
    else:
        messages.error(request, "This school already has a grade scale. Delete it first to reload defaults.")
    return redirect("exams:grade_list")


# -------------------------------------------------------------------- exams ---
@erp_permission_required("exams.view")
def exam_list(request):
    return render(request, "exams/exam_list.html", {
        "exams": Exam.objects.select_related("session", "school"),
    })


@erp_permission_required("exams.manage")
def exam_create(request):
    school = require_school(request)
    if school is None:
        return redirect("exams:list")
    form = ExamForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        exam = form.save(commit=False)
        exam.school = school
        exam.save()
        audit_log("EXAM_CREATED", request=request, school=school, object_type="Exam",
                  object_id=exam.pk, message=f"Exam '{exam.name}' created")
        messages.success(request, "Exam created. Now add its subjects.")
        return redirect("exams:detail", pk=exam.pk)
    return render(request, "form_page.html", {
        "form": form, "title": "New exam", "cancel_url": "exams:list",
    })


@erp_permission_required("exams.view")
def exam_detail(request, pk):
    exam = get_object_or_404(Exam.objects.select_related("session", "school"), pk=pk)
    exam_subjects = list(
        ExamSubject.all_objects.filter(exam=exam).select_related("school_class", "subject")
        .order_by("school_class__display_order", "subject__name")
    )
    blocks, seen = [], {}
    for es in exam_subjects:
        block = seen.get(es.school_class_id)
        if block is None:
            block = {"school_class": es.school_class, "subjects": [], "sections": []}
            seen[es.school_class_id] = block
            blocks.append(block)
        block["subjects"].append(es)
    for sec in Section.all_objects.filter(
        school_id=exam.school_id, school_class_id__in=list(seen)
    ).select_related("school_class"):
        seen[sec.school_class_id]["sections"].append(sec)

    context = {"exam": exam, "blocks": blocks}
    if request.user.has_erp_perm("exams.manage") and not exam.is_published:
        context["form"] = ExamSubjectForm(school=exam.school, exam=exam)
    return render(request, "exams/exam_detail.html", context)


@erp_permission_required("exams.manage")
@require_POST
def exam_subject_add(request, pk):
    exam = get_object_or_404(Exam.objects.select_related("school"), pk=pk)
    if exam.is_published:
        messages.error(request, "Unpublish the exam before changing its subjects.")
        return redirect("exams:detail", pk=exam.pk)
    form = ExamSubjectForm(request.POST, school=exam.school, exam=exam)
    if form.is_valid():
        es = form.save(commit=False)
        es.school = exam.school
        es.exam = exam
        es.save()
        audit_log("EXAM_SUBJECT_ADDED", request=request, school=exam.school,
                  object_type="ExamSubject", object_id=es.pk, message=f"{es} added")
        messages.success(request, "Exam subject added.")
    else:
        flash_form_errors(request, form)
    return redirect("exams:detail", pk=exam.pk)


@erp_permission_required("exams.manage")
@require_POST
def exam_subject_delete(request, pk):
    es = get_object_or_404(
        ExamSubject.objects.select_related("exam", "school_class", "subject", "school"), pk=pk
    )
    exam_pk = es.exam_id
    if es.exam.is_published:
        messages.error(request, "Unpublish the exam before changing its subjects.")
    else:
        label, school = str(es), es.school
        es.delete()  # marks entered for it are removed with it
        audit_log("EXAM_SUBJECT_DELETED", request=request, school=school,
                  object_type="ExamSubject", object_id=pk, message=f"{label} removed")
        messages.success(request, "Exam subject removed (including its marks).")
    return redirect("exams:detail", pk=exam_pk)


@erp_permission_required("exams.publish")
@require_POST
def exam_publish(request, pk):
    exam = get_object_or_404(Exam.objects.select_related("school"), pk=pk)
    action = request.POST.get("action", "")
    if action == "publish":
        if not ExamSubject.all_objects.filter(exam=exam).exists():
            messages.error(request, "Add at least one exam subject before publishing.")
            return redirect("exams:detail", pk=exam.pk)
        exam.is_published = True
    elif action == "unpublish":
        exam.is_published = False
    else:
        messages.error(request, "Invalid action.")
        return redirect("exams:detail", pk=exam.pk)
    exam.save(update_fields=["is_published", "updated_at"])
    audit_log("EXAM_PUBLISHED" if exam.is_published else "EXAM_UNPUBLISHED", request=request,
              school=exam.school, object_type="Exam", object_id=exam.pk,
              message=f"Exam '{exam.name}' {'published' if exam.is_published else 'unpublished'}")
    messages.success(request, "Results published." if exam.is_published else "Results unpublished.")
    return redirect("exams:detail", pk=exam.pk)


# ------------------------------------------------------------- marks entry ---
@erp_permission_required("exams.enter_marks")
def exam_subject_sections(request, pk):
    es = get_object_or_404(
        ExamSubject.objects.select_related("exam", "school_class", "subject"), pk=pk
    )
    return render(request, "exams/exam_subject_sections.html", {
        "es": es, "sections": services.entry_sections(request.user, es),
    })


@erp_permission_required("exams.enter_marks")
def marks_entry(request, pk, section_pk):
    es = get_object_or_404(
        ExamSubject.objects.select_related("exam", "school_class", "subject", "school"), pk=pk
    )
    section = get_object_or_404(
        Section.all_objects.filter(school_id=es.school_id).select_related("school_class"),
        pk=section_pk,
    )
    if not services.can_enter_marks(request.user, es, section):
        raise Http404
    exam = es.exam
    enrollments = services.section_enrollments(exam, section, only_enrolled=True)

    if request.method == "POST":
        entries = {
            e.student_id: (
                request.POST.get(f"marks_{e.student_id}", ""),
                f"absent_{e.student_id}" in request.POST,
            )
            for e in enrollments
        }
        try:
            changed = services.save_marks(es, section, entries, request.user)
        except services.ExamError as exc:
            for error in exc.errors:
                messages.error(request, error)
            messages.error(request, "Nothing was saved.")
        else:
            if changed:
                audit_log("MARKS_SAVED", request=request, school=es.school,
                          object_type="ExamSubject", object_id=es.pk,
                          message=f"Marks of {es} for {section} saved ({changed} changes)")
            messages.success(request, f"Marks saved ({changed} changed).")
        return redirect("exams:marks_entry", pk=es.pk, section_pk=section.pk)

    existing = {m.student_id: m for m in MarkEntry.all_objects.filter(exam_subject=es)}
    rows = [{"enrollment": e, "mark": existing.get(e.student_id)} for e in enrollments]
    return render(request, "exams/marks_entry.html", {
        "es": es, "exam": exam, "section": section, "rows": rows, "locked": exam.is_published,
    })


# ------------------------------------------------------- results & reports ---
@erp_permission_required("exams.view")
def section_results(request, exam_pk, section_pk):
    exam = get_object_or_404(Exam.objects.select_related("session", "school"), pk=exam_pk)
    section = get_object_or_404(
        Section.all_objects.filter(school_id=exam.school_id).select_related("school_class"),
        pk=section_pk,
    )
    exam_subjects, results = services.section_results(exam, section)
    if not exam_subjects:
        messages.error(request, "This exam has no subjects for the class of that section.")
        return redirect("exams:detail", pk=exam.pk)
    return render(request, "exams/section_results.html", {
        "exam": exam, "section": section, "exam_subjects": exam_subjects, "results": results,
    })


def _report_context(exam, student, back_url):
    if student.school_id != exam.school_id:
        raise Http404
    report = services.student_report(exam, student)
    if report is None:
        raise Http404
    return {"exam": exam, "student": student, "report": report, "back_url": back_url}


@erp_permission_required("exams.view")
def report_card(request, exam_pk, student_pk):
    exam = get_object_or_404(Exam.objects.select_related("session", "school"), pk=exam_pk)
    student = get_object_or_404(Student.objects.select_related("school"), pk=student_pk)
    context = _report_context(exam, student, reverse("exams:detail", args=[exam.pk]))
    return render(request, "exams/report_card.html", context)


# ------------------------------------------------------------ parent portal ---
def _portal_student(request, student_pk):
    qs = Student.objects.filter(guardian_links__guardian__user=request.user).distinct()
    return get_object_or_404(qs, pk=student_pk)


@erp_permission_required("portal.view_children")
def portal_results(request, student_pk):
    student = _portal_student(request, student_pk)
    session_ids = list(
        Enrollment.all_objects.filter(student=student).values_list("session_id", flat=True)
    )
    items = []
    for exam in Exam.objects.filter(is_published=True, session_id__in=session_ids).select_related("session"):
        report = services.student_report(exam, student)
        if report and report["rows"]:
            items.append({
                "exam": exam, "result": report["result"],
                "percentage": report["percentage"], "grade": report["grade"],
            })
    return render(request, "exams/portal_results.html", {"student": student, "items": items})


@erp_permission_required("portal.view_children")
def portal_report(request, student_pk, exam_pk):
    student = _portal_student(request, student_pk)
    exam = get_object_or_404(
        Exam.objects.filter(is_published=True).select_related("session", "school"), pk=exam_pk
    )
    context = _report_context(exam, student, reverse("exams:portal_results", args=[student.pk]))
    if not context["report"]["rows"]:
        raise Http404
    return render(request, "exams/report_card.html", context)