from django.urls import path
from . import views_payroll
from . import views, views_staff 

app_name = "hr"

urlpatterns = [
    #path("staff/", views.staff_list, name="staff_list"),
    #path("staff/<int:user_pk>/profile/", views.profile_edit, name="profile_edit"),
    path("staff/", views_staff.staff_list, name="staff_list"),
    path("staff/<int:user_pk>/profile/", views_staff.profile_edit, name="profile_edit"),
    path("holidays/", views.holiday_list, name="holidays"),
    path("holidays/new/", views.holiday_create, name="holiday_create"),
    path("holidays/<int:pk>/delete/", views.holiday_delete, name="holiday_delete"),
    path("leave-types/", views.leave_type_list, name="leave_types"),
    path("leave-types/new/", views.leave_type_create, name="leave_type_create"),
    path("leave-types/<int:pk>/delete/", views.leave_type_delete, name="leave_type_delete"),
    path("leave/", views.my_leave, name="my_leave"),
    path("leave/apply/", views.leave_apply, name="leave_apply"),
    path("leave/<int:pk>/cancel/", views.leave_cancel, name="leave_cancel"),
    path("leave/requests/", views.leave_requests, name="leave_requests"),
    path("leave/requests/<int:pk>/decide/", views.leave_decide, name="leave_decide"),
    path("payroll/", views.payroll, name="payroll"),
    path("payroll/generate/", views.payroll_generate, name="payroll_generate"),
    path("payroll/finalize/", views.payroll_finalize, name="payroll_finalize"),
    path("payroll/payslips/<int:pk>/", views.payslip_detail, name="payslip_detail"),
    path("payroll/payslips/<int:pk>/pay/", views.payslip_pay, name="payslip_pay"),
    path("payslips/", views.my_payslips, name="my_payslips"),
    path("payslips/<int:pk>/", views.my_payslip, name="my_payslip"),
    
    path("staff/<int:user_pk>/", views_staff.staff_detail, name="staff_detail"),
    path("staff/<int:user_pk>/personal/", views_staff.personal_edit, name="personal_edit"),
    path("staff/<int:user_pk>/photo/", views_staff.staff_photo, name="staff_photo"),
    path("staff/<int:user_pk>/qualifications/add/", views_staff.qualification_add, name="qualification_add"),
    path("staff/qualifications/<int:pk>/delete/", views_staff.qualification_delete, name="qualification_delete"),
    path("staff/<int:user_pk>/family/add/", views_staff.family_add, name="family_add"),
    path("staff/family/<int:pk>/delete/", views_staff.family_delete, name="family_delete"),
    path("staff/<int:user_pk>/documents/add/", views_staff.document_upload, name="document_upload"),
    path("staff/documents/<int:pk>/file/", views_staff.document_file, name="document_file"),
    path("staff/documents/<int:pk>/delete/", views_staff.document_delete, name="document_delete"),
    path("staff/<int:user_pk>/separate/", views_staff.staff_separate, name="staff_separate"),
    path("staff/<int:user_pk>/reinstate/", views_staff.staff_reinstate, name="staff_reinstate"),
    path("staff/<int:user_pk>/reveal/<slug:which>/", views_staff.staff_reveal, name="staff_reveal"),
    #payroll
    path("payroll/settings/", views_payroll.payroll_settings, name="payroll_settings"),
    path("staff/<int:user_pk>/salary/", views_payroll.salary_changes, name="salary_changes"),
    path("salary/<int:pk>/delete/", views_payroll.salary_delete, name="salary_delete"),
]