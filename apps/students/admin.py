from django.contrib import admin

from .models import (
    AdmissionApplication, Enrollment, Guardian, StatusHistory, Student, StudentGuardian,
    GuardianDocument, GuardianPersonal, StudentDocument, StudentPersonal,
)


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("admission_no", "first_name", "last_name", "school", "status")
    list_filter = ("school", "status")
    search_fields = ("admission_no", "first_name", "last_name")


@admin.register(Guardian)
class GuardianAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "school", "user")
    list_filter = ("school",)
    search_fields = ("name", "phone")


admin.site.register(StudentGuardian)
admin.site.register(Enrollment)
admin.site.register(StatusHistory)


@admin.register(AdmissionApplication)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("applicant_first_name", "applicant_last_name", "school", "status")
    list_filter = ("school", "status")

@admin.register(StudentPersonal)
class StudentPersonalAdmin(admin.ModelAdmin):
    exclude = ("aadhaar_enc", "pan_enc")


@admin.register(GuardianPersonal)
class GuardianPersonalAdmin(admin.ModelAdmin):
    exclude = ("aadhaar_enc", "pan_enc", "photo")


@admin.register(StudentDocument)
class StudentDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "doc_type", "student", "school")
    exclude = ("file",)


@admin.register(GuardianDocument)
class GuardianDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "doc_type", "guardian", "school")
    exclude = ("file",)
