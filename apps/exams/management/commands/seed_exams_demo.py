from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import SchoolClass, Subject
from apps.exams import services
from apps.exams.models import Exam, ExamSubject
from apps.tenants.models import School


class Command(BaseCommand):
    help = "Adds the default grade scale and a 'Term 1' exam to the demo schools (DEV ONLY). Re-runnable."

    @transaction.atomic
    def handle(self, *args, **options):
        for school in School.objects.filter(code__in=["demo-a", "demo-b"]):
            services.create_default_bands(school)
            session = school.current_session
            if session is None:
                continue
            exam, _ = Exam.all_objects.get_or_create(school=school, session=session, name="Term 1")
            subjects = list(Subject.all_objects.filter(school=school, is_active=True))
            for school_class in SchoolClass.all_objects.filter(school=school):
                for subject in subjects:
                    ExamSubject.all_objects.get_or_create(
                        school=school, exam=exam, school_class=school_class, subject=subject,
                        defaults={"max_marks": 100, "pass_marks": 33},
                    )
            if not subjects:
                self.stdout.write("No subjects found. Run seed_academics_demo first for exam subjects.")
        self.stdout.write(self.style.SUCCESS("Demo grade scale and exam ready."))