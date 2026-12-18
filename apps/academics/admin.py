from django.contrib import admin

from .models import Period, SchoolClass, Section, Subject, SubjectAssignment, TimetableEntry


@admin.register(SchoolClass)
class SchoolClassAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "display_order")
    list_filter = ("school",)


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "school")
    list_filter = ("school",)


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "school", "is_active")
    list_filter = ("school", "is_active")


@admin.register(SubjectAssignment)
class SubjectAssignmentAdmin(admin.ModelAdmin):
    list_display = ("section", "subject", "teacher", "school")
    list_filter = ("school",)


@admin.register(Period)
class PeriodAdmin(admin.ModelAdmin):
    list_display = ("name", "order", "start_time", "end_time", "is_break", "school")
    list_filter = ("school",)


@admin.register(TimetableEntry)
class TimetableEntryAdmin(admin.ModelAdmin):
    list_display = ("section", "day", "period", "assignment", "school")
    list_filter = ("school", "day")