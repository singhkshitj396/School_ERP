from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import SchoolClass
from apps.fees import services
from apps.fees.models import FeeHead, FeeStructure
from apps.tenants.models import School


class Command(BaseCommand):
    help = "Adds fee heads, structure and 'Term 1 fees' invoices to the demo schools (DEV ONLY). Re-runnable."

    @transaction.atomic
    def handle(self, *args, **options):
        for school in School.objects.filter(code__in=["demo-a", "demo-b"]):
            session = school.current_session
            if session is None:
                continue
            tuition, _ = FeeHead.all_objects.get_or_create(school=school, name="Tuition")
            exam, _ = FeeHead.all_objects.get_or_create(school=school, name="Exam fee")
            due = services.local_today(school) + timedelta(days=30)
            for school_class in SchoolClass.all_objects.filter(school=school):
                for head, amount in ((tuition, "1000"), (exam, "200")):
                    FeeStructure.all_objects.get_or_create(
                        school=school, session=session, school_class=school_class,
                        fee_head=head, defaults={"amount": Decimal(amount)},
                    )
                services.generate_invoices(
                    school=school, session=session, school_class=school_class,
                    fee_heads=[tuition, exam], title="Term 1 fees", due_date=due,
                )
        self.stdout.write(self.style.SUCCESS("Demo fees ready."))