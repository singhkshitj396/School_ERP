from django.contrib import admin

from .models import Exam, ExamSubject, GradeBand, MarkEntry


@admin.register(GradeBand)
class GradeBandAdmin(admin.ModelAdmin):
    list_display = ("grade", "min_percent", "remark", "school")
    list_filter = ("school",)


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ("name", "session", "school", "is_published")
    list_filter = ("school", "is_published")


@admin.register(ExamSubject)
class ExamSubjectAdmin(admin.ModelAdmin):
    list_display = ("exam", "school_class", "subject", "max_marks", "pass_marks", "school")
    list_filter = ("school",)


@admin.register(MarkEntry)
class MarkEntryAdmin(admin.ModelAdmin):
    list_display = ("exam_subject", "student", "marks", "is_absent", "entered_by", "school")
    list_filter = ("school",)