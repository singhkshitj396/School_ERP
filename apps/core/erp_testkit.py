from datetime import date

from django.test import TestCase

from apps.academics.models import SchoolClass, Section
from apps.accounts.models import Role, User
from apps.tenants.models import AcademicSession, School, SubscriptionPlan

PW = "Pass@12345"


def make_student(school, school_class, section, first="Test", roll=None):
    from apps.students import services
    from apps.students.models import Student

    student = Student(
        school=school, first_name=first, last_name="Pupil", date_of_birth=date(2018, 1, 1),
        gender="M", admission_date=date(2026, 4, 15),
    )
    return services.admit_student(
        student=student, school_class=school_class, section=section, roll_number=roll
    )


class BaseERPTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan = SubscriptionPlan.objects.create(
            name="Basic", code="basic", max_students=100, max_staff=10
        )
        cls.a = School.objects.create(name="School A", code="a", plan=cls.plan)
        cls.b = School.objects.create(name="School B", code="b", plan=cls.plan)
        cls.session_a = AcademicSession.all_objects.create(
            school=cls.a, name="2026-27", start_date=date(2026, 4, 1),
            end_date=date(2027, 3, 31), is_current=True,
        )
        AcademicSession.all_objects.create(
            school=cls.b, name="2026-27", start_date=date(2026, 4, 1),
            end_date=date(2027, 3, 31), is_current=True,
        )
        cls.class1 = SchoolClass.all_objects.create(school=cls.a, name="Class 1", display_order=1)
        cls.class2 = SchoolClass.all_objects.create(school=cls.a, name="Class 2", display_order=2)
        cls.sec1 = Section.all_objects.create(school=cls.a, school_class=cls.class1, name="A")
        cls.sec2 = Section.all_objects.create(school=cls.a, school_class=cls.class2, name="A")
        cls.class_b = SchoolClass.all_objects.create(school=cls.b, name="B-Class", display_order=1)
        cls.sec_b = Section.all_objects.create(school=cls.b, school_class=cls.class_b, name="A")

        admin_role_a = Role.all_objects.get(school=cls.a, code="school_admin")
        teacher_role_a = Role.all_objects.get(school=cls.a, code="teacher")
        admin_role_b = Role.all_objects.get(school=cls.b, code="school_admin")
        cls.admin_a = User.objects.create_user(
            "admin_a", "admin_a@example.com", PW, school=cls.a, role=admin_role_a
        )
        cls.teacher_a = User.objects.create_user(
            "teacher_a", "teacher_a@example.com", PW, school=cls.a, role=teacher_role_a
        )
        cls.admin_b = User.objects.create_user(
            "admin_b", "admin_b@example.com", PW, school=cls.b, role=admin_role_b
        )