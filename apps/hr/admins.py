from django.contrib import admin

from .models import Holiday, LeaveRequest, LeaveType, Payslip, StaffProfile, PayrollSettings, SalaryRevision
from .models import StaffDocument, StaffFamilyMember, StaffPersonal, StaffQualification

admin.site.register(StaffQualification)
admin.site.register(StaffFamilyMember)


@admin.register(StaffPersonal)
class StaffPersonalAdmin(admin.ModelAdmin):
    exclude = ("aadhaar_enc", "pan_enc", "bank_account_enc")


@admin.register(StaffDocument)
class StaffDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "doc_type", "profile", "school")
    exclude = ("file",)

class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    list_display = ("employee_code", "user", "school", "joining_date", "is_active")
    list_filter = ("school", "is_active")


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "name", "school")
    list_filter = ("school",)


@admin.register(LeaveType)
class LeaveTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "days_per_year", "is_paid", "school")
    list_filter = ("school",)


@admin.register(LeaveRequest)
class LeaveRequestAdmin(ReadOnlyAdmin):
    list_display = ("user", "leave_type", "start_date", "end_date", "days", "status", "school")
    list_filter = ("school", "status")


@admin.register(Payslip)
class PayslipAdmin(ReadOnlyAdmin):
    list_display = ("user", "year", "month", "net_pay", "status", "school")
    list_filter = ("school", "status")

admin.site.register(PayrollSettings)
admin.site.register(SalaryRevision)