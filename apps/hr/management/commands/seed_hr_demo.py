from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import User
from apps.hr.models import Holiday, LeaveType, StaffProfile
from apps.tenants.models import School


class Command(BaseCommand):
    help = "Adds leave types, holidays and staff profiles to the demo schools (DEV ONLY). Re-runnable."

    @transaction.atomic
    def handle(self, *args, **options):
        for school in School.objects.filter(code__in=["demo-a", "demo-b"]):
            for name, days, paid in (("Casual leave", 12, True), ("Sick leave", 10, True),
                                     ("Unpaid leave", 0, False)):
                LeaveType.all_objects.get_or_create(
                    school=school, name=name, defaults={"days_per_year": days, "is_paid": paid})
            for day, name in ((date(2026, 8, 15), "Independence Day"), (date(2027, 1, 26), "Republic Day")):
                Holiday.all_objects.get_or_create(school=school, date=day, defaults={"name": name})
            staff = User.objects.filter(school=school, is_superuser=False).exclude(
                role__code__in=["parent", "student"]).order_by("username")
            for number, user in enumerate(staff, start=1):
                StaffProfile.all_objects.get_or_create(
                    school=school, user=user,
                    defaults={
                        "employee_code": f"EMP{number:03d}", "designation": user.role.name if user.role else "",
                        "joining_date": date(2026, 4, 1), "basic_salary": Decimal("25000"),
                        "allowances": Decimal("5000"), "deductions": Decimal("1000"),
                        "track_attendance": False,
                    },
                )
        self.stdout.write(self.style.SUCCESS("Demo HR data ready (attendance tracking is off for demo staff)."))