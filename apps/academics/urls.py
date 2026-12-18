from django.urls import path

from . import views, views_timetable as tt

app_name = "academics"

urlpatterns = [
    path("classes/", views.class_list, name="class_list"),
    path("classes/new/", views.class_create, name="class_create"),
    path("classes/<int:pk>/delete/", views.class_delete, name="class_delete"),
    path("sections/new/", views.section_create, name="section_create"),
    path("sections/<int:pk>/delete/", views.section_delete, name="section_delete"),
    path("sessions/", views.session_list, name="session_list"),
    path("sessions/new/", views.session_create, name="session_create"),
    path("sessions/<int:pk>/current/", views.session_set_current, name="session_set_current"),
    # subjects and periods
    path("subjects/", tt.subject_list, name="subject_list"),
    path("subjects/new/", tt.subject_create, name="subject_create"),
    path("subjects/<int:pk>/delete/", tt.subject_delete, name="subject_delete"),
    path("periods/", tt.period_list, name="period_list"),
    path("periods/new/", tt.period_create, name="period_create"),
    path("periods/<int:pk>/delete/", tt.period_delete, name="period_delete"),
    # timetable
    path("timetable/", tt.timetable_home, name="timetable_home"),
    path("timetable/section/<int:section_pk>/", tt.section_timetable, name="section_timetable"),
    path("timetable/section/<int:section_pk>/save/", tt.section_timetable_save, name="section_timetable_save"),
    path("timetable/section/<int:section_pk>/subjects/", tt.section_subjects, name="section_subjects"),
    path("timetable/section/<int:section_pk>/subjects/add/", tt.assignment_create, name="assignment_create"),
    path("timetable/assignments/<int:pk>/teacher/", tt.assignment_teacher, name="assignment_teacher"),
    path("timetable/assignments/<int:pk>/delete/", tt.assignment_delete, name="assignment_delete"),
    path("timetable/teacher/", tt.teacher_timetable, name="my_timetable"),
    path("timetable/teacher/<int:pk>/", tt.teacher_timetable, name="teacher_timetable"),
]