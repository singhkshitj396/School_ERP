from django.contrib import admin

from .models import AttendancePunch, AttendanceSettings, CampusZone, StudentAttendanceMark


@admin.register(CampusZone)
class CampusZoneAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "latitude", "longitude", "radius_m", "is_active")
    list_filter = ("school",)


admin.site.register(AttendanceSettings)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttendancePunch)
class AttendancePunchAdmin(ReadOnlyAdmin):
    list_display = ("punched_at", "user", "student", "punch_type", "method", "status", "school")
    list_filter = ("school", "status", "method")


@admin.register(StudentAttendanceMark)
class StudentAttendanceMarkAdmin(ReadOnlyAdmin):
    list_display = ("date", "student", "status", "marked_by", "school")
    list_filter = ("school", "status")