from django.core.management.base import BaseCommand
from django.db import transaction

from apps.library import services
from apps.library.models import Book
from apps.tenants.models import School

BOOKS = [
    ("Mathematics Class 1", "NCERT", "Maths", 3),
    ("English Reader", "NCERT", "English", 2),
    ("General Science", "R. Sharma", "Science", 2),
]


class Command(BaseCommand):
    help = "Adds a few demo books and copies to the demo schools (DEV ONLY). Re-runnable."

    @transaction.atomic
    def handle(self, *args, **options):
        for school in School.objects.filter(code__in=["demo-a", "demo-b"]):
            for title, author, category, copies in BOOKS:
                book, created = Book.all_objects.get_or_create(
                    school=school, title=title, defaults={"author": author, "category": category})
                if created:
                    services.add_copies(book, copies)
        self.stdout.write(self.style.SUCCESS("Demo library ready."))