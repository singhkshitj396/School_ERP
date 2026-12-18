from django.urls import path

from . import views

app_name = "exams"

urlpatterns = [
    path("", views.exam_list, name="list"),
    path("new/", views.exam_create, name="new"),
    path("<int:pk>/", views.exam_detail, name="detail"),
    path("<int:pk>/subjects/add/", views.exam_subject_add, name="subject_add"),
    path("<int:pk>/publish/", views.exam_publish, name="publish"),
    path("subjects/<int:pk>/delete/", views.exam_subject_delete, name="subject_delete"),
    path("subjects/<int:pk>/marks/", views.exam_subject_sections, name="subject_sections"),
    path("subjects/<int:pk>/marks/<int:section_pk>/", views.marks_entry, name="marks_entry"),
    path("<int:exam_pk>/section/<int:section_pk>/results/", views.section_results, name="section_results"),
    path("<int:exam_pk>/student/<int:student_pk>/", views.report_card, name="report_card"),
    path("grades/", views.grade_list, name="grade_list"),
    path("grades/new/", views.grade_create, name="grade_create"),
    path("grades/defaults/", views.grade_defaults, name="grade_defaults"),
    path("grades/<int:pk>/delete/", views.grade_delete, name="grade_delete"),
    path("portal/<int:student_pk>/", views.portal_results, name="portal_results"),
    path("portal/<int:student_pk>/<int:exam_pk>/", views.portal_report, name="portal_report"),
]