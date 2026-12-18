from datetime import date

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import SchoolClass, Section
from apps.accounts.models import Role, User
from apps.accounts.services import create_default_roles
from apps.students import services
from apps.students.models import Student
from apps.tenants.models import AcademicSession, School, SchoolSettings, SubscriptionPlan

PEOPLE = {
    "demo-a": [
        ("Aarav", "Sharma", "M", "Class 1"), ("Diya", "Verma", "F", "Class 1"),
        ("Kabir", "Singh", "M", "Class 2"), ("Ananya", "Gupta", "F", "Class 3"),
    ],
    "demo-b": [
        ("Bhavya", "Mishra", "F", "Class 1"), ("Yash", "Tiwari", "M", "Class 2"),
    ],
}


def seed_students(school):
    """Returns the first student created, or None if the school already has students."""
    if Student.all_objects.filter(school=school).exists():
        return None
    made = {}
    for order, cname in enumerate(["Class 1", "Class 2", "Class 3"], start=1):
        sc, _ = SchoolClass.all_objects.get_or_create(
            school=school, name=cname, defaults={"display_order": order}
        )
        sec, _ = Section.all_objects.get_or_create(school=school, school_class=sc, name="A")
        made[cname] = (sc, sec)
    first = None
    for i, (fn, ln, gender, cname) in enumerate(PEOPLE[school.code], start=1):
        sc, sec = made[cname]
        student = Student(
            school=school, first_name=fn, last_name=ln, date_of_birth=date(2015, 6, 15),
            gender=gender, admission_date=date(2026, 4, 1),
        )
        services.admit_student(student=student, school_class=sc, section=sec, roll_number=i)
        if first is None:
            first = student
    return first


class Command(BaseCommand):
    help = "Creates demo plans, two schools, sessions, roles, users and students (DEV ONLY). Re-runnable."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="Demo@12345")

    @transaction.atomic
    def handle(self, *args, **options):
        password = options["password"]

        basic, _ = SubscriptionPlan.objects.get_or_create(
            code="basic",
            defaults={"name": "Basic", "max_students": 500, "max_staff": 50, "price_monthly": 999},
        )
        SubscriptionPlan.objects.get_or_create(
            code="pro",
            defaults={"name": "Pro", "max_students": 3000, "max_staff": 300, "price_monthly": 4999},
        )

        schools = {}
        for code, name, theme in [
            ("demo-a", "Demo Public School A", "royal-blue"),
            ("demo-b", "Demo Public School B", "emerald-glass"),
        ]:
            school, _ = School.objects.get_or_create(
                code=code, defaults={"name": name, "plan": basic, "default_theme": theme}
            )
            SchoolSettings.objects.get_or_create(school=school)
            AcademicSession.all_objects.get_or_create(
                school=school,
                name="2026-27",
                defaults={
                    "start_date": date(2026, 4, 1),
                    "end_date": date(2027, 3, 31),
                    "is_current": True,
                },
            )
            create_default_roles(school)
            schools[code] = school

        call_command("sync_default_permissions")

        if not User.objects.filter(username="superadmin").exists():
            User.objects.create_superuser("superadmin", "super@example.com", password)

        demo_users = [
            ("admin_a", "demo-a", "school_admin", "9000000001"),
            ("teacher_a", "demo-a", "teacher", "9000000002"),
            ("admin_b", "demo-b", "school_admin", "9000000003"),
        ]
        for username, code, role_code, phone in demo_users:
            school = schools[code]
            role = Role.all_objects.get(school=school, code=role_code)
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"email": f"{username}@example.com", "school": school,
                          "role": role, "phone": phone},
            )
            if created:
                user.set_password(password)
                user.save()
            elif user.role_id is None:
                user.role = role
                user.save(update_fields=["role"])

        for code, school in schools.items():
            first = seed_students(school)
            if code == "demo-a" and first is not None:
                link = services.add_guardian(
                    first, name="Rajesh Sharma", relation="father", phone="9000000010",
                    email="parent_a@example.com", is_primary=True,
                )
                parent_role = Role.all_objects.get(school=school, code="parent")
                parent, created = User.objects.get_or_create(
                    username="parent_a",
                    defaults={"email": "parent_a@example.com", "school": school,
                              "role": parent_role, "phone": "9000000010"},
                )
                if created:
                    parent.set_password(password)
                    parent.save()
                guardian = link.guardian
                guardian.user = parent
                guardian.save(update_fields=["user", "updated_at"])

        self.stdout.write(self.style.SUCCESS(
            "Seeded. Users: superadmin, admin_a, teacher_a, admin_b, parent_a | "
            f"password: {password}"
        ))