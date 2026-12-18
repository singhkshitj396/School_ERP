from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from .forms import SchoolProfileForm

SECTIONS = [
    ("School", [("School profile, logo and colours", "schoolsettings:profile", "settings.manage"),
                ("License and subscription", "licensing:license", "settings.manage"),
                        ("ID card design", "idcards:design", "idcards.manage"),]),
    ("Academics", [
        ("Academic sessions", "academics:session_list", "academics.manage"),
        ("Classes and sections", "academics:class_list", "academics.manage"),
        ("Subjects", "academics:subject_list", "academics.manage"),
        ("Periods", "academics:period_list", "academics.manage"),
        ("Grade scale", "exams:grade_list", "exams.manage"),
    ]),
    ("Attendance", [
        ("Attendance rules", "attendance:settings", "attendance.manage"),
        ("Geofence zones", "attendance:zone_list", "attendance.manage"),
        ("Face kiosks", "biometrics:device_list", "biometrics.view"),
    ]),
    ("Fees", [
        ("Fee heads", "fees:head_list", "fees.manage"),
        ("Fee structure", "fees:structure_list", "fees.manage"),
        ("Late fee rules", "fees:settings", "fees.manage"),
    ]),
    ("HR and payroll", [
        ("Leave types", "hr:leave_types", "hr.manage"),
        ("Holidays", "hr:holidays", "hr.manage"),
        ("Weekly offs, PF and ESI", "hr:payroll_settings", "hr.payroll"),
    ]),
    ("Library", [("Loan rules and fines", "library:settings", "library.manage")]),
    ("People", [
        ("Users", "accounts:user_list", "accounts.manage_users"),
        ("Roles and permissions", "accounts:role_list", "accounts.manage_roles"),
    ]),
]


@login_required
def hub(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    sections = []
    for title, items in SECTIONS:
        links = []
        for label, name, perm in items:
            if not request.user.has_erp_perm(perm):
                continue
            try:
                links.append((label, reverse(name)))
            except NoReverseMatch:
                continue
        if links:
            sections.append((title, links))
    if not sections:
        raise PermissionDenied
    return render(request, "schoolsettings/hub.html", {
        "sections": sections, "show_backup_help": request.user.has_erp_perm("settings.manage")})


@erp_permission_required("settings.manage")
def profile(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    form = SchoolProfileForm(request.POST or None, request.FILES or None, instance=school)
    if request.method == "POST" and form.is_valid():
        changed = list(form.changed_data)
        form.save()
        audit_log("SCHOOL_PROFILE_CHANGED", request=request, school=school,
                  message="School profile changed", metadata={"fields": changed})
        messages.success(request, "School profile saved.")
        return redirect("schoolsettings:hub")
    return render(request, "schoolsettings/profile.html", {"form": form, "school": school})