from datetime import time

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import User
from apps.academics import services
from apps.academics.models import (
    Period, Section, Subject, SubjectAssignment, TimetableEntry,
)
from apps.tenants.models import School

PERIODS = [
    ("Period 1", time(9, 0), time(9, 45), False),
    ("Period 2", time(9, 45), time(10, 30), False),
    ("Break", time(10, 30), time(10, 45), True),
    ("Period 3", time(10, 45), time(11, 30), False),
    ("Period 4", time(11, 30), time(12, 15), False),
]
SUBJECTS = [("Mathematics", "MATH"), ("English", "ENG"), ("Science", "SCI")]


class Command(BaseCommand):
    help = "Adds demo subjects, periods and a sample timetable to the demo schools (DEV ONLY). Re-runnable."

    @transaction.atomic
    def handle(self, *args, **options):
        for school in School.objects.filter(code__in=["demo-a", "demo-b"]):
            subjects = {}
            for name, code in SUBJECTS:
                subjects[code], _ = Subject.all_objects.get_or_create(
                    school=school, code=code, defaults={"name": name}
                )
            for order, (name, start, end, is_break) in enumerate(PERIODS, start=1):
                Period.all_objects.get_or_create(
                    school=school, order=order,
                    defaults={"name": name, "start_time": start, "end_time": end, "is_break": is_break},
                )
            lesson_periods = list(
                Period.all_objects.filter(school=school, is_break=False).order_by("order")
            )
            teacher = User.objects.filter(school=school, role__code="teacher").first()

            sections = list(
                Section.all_objects.filter(school=school).select_related("school_class")
            )
            for index, section in enumerate(sections):
                maths = None
                for code, subject in subjects.items():
                    assignment, _ = SubjectAssignment.all_objects.get_or_create(
                        school=school, section=section, subject=subject,
                        defaults={"teacher": teacher if code == "MATH" else None},
                    )
                    if code == "MATH":
                        maths = assignment
                has_entries = TimetableEntry.all_objects.filter(
                    school=school, section=section
                ).exists()
                if not has_entries and lesson_periods:
                    period = lesson_periods[index % len(lesson_periods)]
                    services.save_section_timetable(section, {(0, period): maths})
        self.stdout.write(self.style.SUCCESS("Demo subjects, periods and timetable ready."))