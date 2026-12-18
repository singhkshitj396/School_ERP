from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.academics.models import SchoolClass
from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms import (
    AdmissionForm, ApplicationForm, ConvertForm, EnrollmentForm, GuardianForm,
    PromoteForm, StatusChangeForm, StudentForm,
)
from .models import AdmissionApplication, Enrollment, Guardian, Student, StudentGuardian


# ---------------------------------------------------------------- students ---
@erp_permission_required("students.view")
def student_list(request):
    school = request.school
    session = school.current_session if school else None
    qs = Student.objects.all()

    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(admission_no__icontains=q)
        )
    status = request.GET.get("status", "").strip()
    if status in dict(Student.Status.choices):
        qs = qs.filter(status=status)
    class_id = request.GET.get("cls", "").strip()
    if session is not None and class_id.isdigit():
        qs = qs.filter(enrollments__session=session, enrollments__school_class_id=int(class_id))
    if session is not None:
        qs = qs.prefetch_related(Prefetch(
            "enrollments",
            queryset=Enrollment.objects.filter(session=session).select_related("school_class", "section"),
            to_attr="current_enrollments",
        ))

    page = Paginator(qs.order_by("first_name", "last_name", "pk"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "students/student_list.html", {
        "page": page, "q": q, "selected_status": status, "selected_class": class_id,
        "status_choices": Student.Status.choices,
        "classes": SchoolClass.objects.all(),
        "qs_params": urlencode(params),
        "session": session,
    })


@erp_permission_required("students.manage")
def student_create(request):
    school = require_school(request)
    if school is None:
        return redirect("students:list")
    if school.current_session is None:
        messages.error(request, "Set a current academic session first.")
        return redirect("academics:session_list")

    form = AdmissionForm(request.POST or None, request.FILES or None, school=school)
    if request.method == "POST" and form.is_valid():
        student = form.save(commit=False)
        student.school = school
        try:
            services.admit_student(
                student=student,
                school_class=form.cleaned_data["school_class"],
                section=form.cleaned_data["section"],
                roll_number=form.cleaned_data["roll_number"],
                user=request.user,
            )
        except services.StudentServiceError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("STUDENT_ADMITTED", request=request, school=school,
                      object_type="Student", object_id=student.pk,
                      message=f"Student '{student.full_name}' admitted ({student.admission_no})")
            messages.success(request, "Student admitted.")
            return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": "Admit student", "multipart": True,
        "cancel_url": "students:list",
    })


@erp_permission_required("students.view")
def student_detail(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    return render(request, "students/student_detail.html", {
        "student": student,
        "enrollments": student.enrollments.select_related(
            "session", "school_class", "section").order_by("-session__start_date"),
        "guardian_links": student.guardian_links.select_related("guardian"),
        "history": student.status_history.select_related("changed_by"),
    })


@erp_permission_required("students.manage")
def student_edit(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    form = StudentForm(request.POST or None, request.FILES or None,
                       instance=student, school=student.school)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("STUDENT_UPDATED", request=request, school=student.school,
                  object_type="Student", object_id=student.pk,
                  message=f"Student '{student.full_name}' updated")
        messages.success(request, "Student saved.")
        return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Edit {student.full_name}", "multipart": True,
        "cancel_url": "students:list",
    })


@erp_permission_required("students.manage")
def student_enrollment_edit(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    session = student.school.current_session
    enrollment = (
        Enrollment.objects.filter(student=student, session=session).first() if session else None
    )
    if enrollment is None:
        messages.error(request, "This student has no enrollment in the current session.")
        return redirect("students:detail", pk=student.pk)
    form = EnrollmentForm(request.POST or None, instance=enrollment, school=student.school)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("ENROLLMENT_UPDATED", request=request, school=student.school,
                  object_type="Student", object_id=student.pk,
                  message=f"Class/section of '{student.full_name}' changed in {session.name}")
        messages.success(request, "Enrollment saved.")
        return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Class and section of {student.full_name} ({session.name})",
        "cancel_url": "students:list",
    })


@erp_permission_required("students.change_status")
def student_status(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    if not services.ALLOWED_TRANSITIONS.get(student.status):
        messages.error(request, "No status changes are possible from the current status.")
        return redirect("students:detail", pk=student.pk)
    form = StatusChangeForm(request.POST or None, student=student)
    if request.method == "POST" and form.is_valid():
        try:
            services.change_status(
                student=student, new_status=form.cleaned_data["new_status"],
                reason=form.cleaned_data["reason"], user=request.user,
                effective_date=form.cleaned_data["effective_date"],
            )
        except services.StudentServiceError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("STUDENT_STATUS_CHANGED", request=request, school=student.school,
                      object_type="Student", object_id=student.pk,
                      message=f"'{student.full_name}' is now {student.status}")
            messages.success(request, "Status updated.")
            return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Change status of {student.full_name}",
        "cancel_url": "students:list",
    })


# --------------------------------------------------------------- guardians ---
@erp_permission_required("students.manage")
def guardian_add(request, pk):
    student = get_object_or_404(Student.objects.select_related("school"), pk=pk)
    form = GuardianForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        services.add_guardian(
            student, name=d["name"], relation=d["relation"], phone=d["phone"],
            email=d["email"], occupation=d["occupation"], is_primary=d["is_primary"],
        )
        audit_log("GUARDIAN_LINKED", request=request, school=student.school,
                  object_type="Student", object_id=student.pk,
                  message=f"Guardian linked to '{student.full_name}'")
        messages.success(request, "Guardian saved.")
        return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Add guardian for {student.full_name}",
        "cancel_url": "students:list",
    })


@erp_permission_required("students.manage")
@require_POST
def guardian_remove(request, link_pk):
    link = get_object_or_404(StudentGuardian.objects.select_related("student", "guardian"), pk=link_pk)
    student = link.student
    link.delete()
    audit_log("GUARDIAN_UNLINKED", request=request, school=student.school,
              object_type="Student", object_id=student.pk,
              message=f"Guardian unlinked from '{student.full_name}'")
    messages.success(request, "Guardian unlinked.")
    return redirect("students:detail", pk=student.pk)


@erp_permission_required("accounts.manage_users")
@require_POST
def guardian_create_login(request, pk):
    guardian = get_object_or_404(Guardian.objects.select_related("school"), pk=pk)
    try:
        user, password = services.create_guardian_login(guardian)
    except services.StudentServiceError as exc:
        messages.error(request, str(exc))
        return redirect("students:list")
    audit_log("PARENT_LOGIN_CREATED", request=request, school=guardian.school,
              object_type="User", object_id=user.pk,
              message=f"Parent login '{user.username}' created")
    # Rendered directly (no redirect) so the password is not stored in the messages backend.
    return render(request, "students/credentials.html", {
        "guardian": guardian, "login_username": user.username, "login_password": password,
    })


# ---------------------------------------------------------------- promotion ---
@erp_permission_required("students.manage")
def promote(request):
    school = require_school(request)
    if school is None:
        return redirect("students:list")
    form = PromoteForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            created, skipped = services.promote_students(
                school=school, from_session=d["from_session"], from_class=d["from_class"],
                to_session=d["to_session"], to_class=d["to_class"], to_section=d["to_section"],
            )
        except services.StudentServiceError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("STUDENTS_PROMOTED", request=request, school=school,
                      message=f"{created} students promoted to {d['to_class'].name} ({d['to_session'].name})",
                      metadata={"created": created, "skipped": skipped})
            messages.success(request, f"{created} promoted, {skipped} already enrolled in the target session.")
            return redirect("students:list")
    return render(request, "form_page.html", {
        "form": form, "title": "Promote students to a new session",
        "submit_label": "Promote", "cancel_url": "students:list",
    })


# ------------------------------------------------------------- applications ---
@erp_permission_required("admissions.view")
def application_list(request):
    qs = AdmissionApplication.objects.select_related("class_applied")
    status = request.GET.get("status", "").strip()
    if status in dict(AdmissionApplication.Status.choices):
        qs = qs.filter(status=status)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "students/application_list.html", {
        "page": page, "selected_status": status,
        "status_choices": AdmissionApplication.Status.choices,
        "target_choices": [
            (v, l) for v, l in AdmissionApplication.Status.choices
            if v in services.APPLICATION_TARGETS
        ],
    })


@erp_permission_required("admissions.manage")
def application_create(request):
    school = require_school(request)
    if school is None:
        return redirect("students:application_list")
    form = ApplicationForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        app = form.save(commit=False)
        app.school = school
        app.save()
        audit_log("APPLICATION_CREATED", request=request, school=school,
                  object_type="AdmissionApplication", object_id=app.pk,
                  message=f"Application for '{app.applicant_name}' created")
        messages.success(request, "Application saved.")
        return redirect("students:application_list")
    return render(request, "form_page.html", {
        "form": form, "title": "New admission application",
        "cancel_url": "students:application_list",
    })


@erp_permission_required("admissions.manage")
@require_POST
def application_status(request, pk):
    app = get_object_or_404(AdmissionApplication, pk=pk)
    try:
        services.set_application_status(app, request.POST.get("status", ""))
    except services.StudentServiceError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("APPLICATION_STATUS", request=request, school=app.school,
                  object_type="AdmissionApplication", object_id=app.pk,
                  message=f"Application '{app.applicant_name}' set to {app.status}")
        messages.success(request, "Status updated.")
    return redirect("students:application_list")


@erp_permission_required("admissions.manage", "students.manage")
def application_convert(request, pk):
    app = get_object_or_404(AdmissionApplication.objects.select_related("school", "class_applied"), pk=pk)
    if app.status != AdmissionApplication.Status.ACCEPTED.value:
        messages.error(request, "Only accepted applications can be enrolled.")
        return redirect("students:application_list")
    form = ConvertForm(request.POST or None, application=app)
    if request.method == "POST" and form.is_valid():
        try:
            student = services.convert_application(
                app, section=form.cleaned_data["section"],
                roll_number=form.cleaned_data["roll_number"], user=request.user,
            )
        except services.StudentServiceError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("APPLICATION_ENROLLED", request=request, school=app.school,
                      object_type="Student", object_id=student.pk,
                      message=f"Applicant '{app.applicant_name}' enrolled as {student.admission_no}")
            messages.success(request, "Applicant enrolled as a student.")
            return redirect("students:detail", pk=student.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Enrol {app.applicant_name} ({app.class_applied.name})",
        "submit_label": "Enrol", "cancel_url": "students:application_list",
    })


# ------------------------------------------------------------ parent portal ---
def _portal_students(request):
    guardian = Guardian.objects.filter(user=request.user).first()
    if guardian is None:
        return Student.objects.none()
    return Student.objects.filter(guardian_links__guardian=guardian).distinct()


@erp_permission_required("portal.view_children")
def portal_children(request):
    return render(request, "students/portal_children.html", {
        "children": _portal_students(request).order_by("first_name", "pk"),
    })


@erp_permission_required("portal.view_children")
def portal_child(request, pk):
    student = get_object_or_404(_portal_students(request).select_related("school"), pk=pk)
    session = student.school.current_session
    enrollment = None
    if session is not None:
        enrollment = (
            Enrollment.objects.filter(student=student, session=session)
            .select_related("school_class", "section").first()
        )
    return render(request, "students/portal_child.html", {
        "student": student, "enrollment": enrollment, "session": session,
    })