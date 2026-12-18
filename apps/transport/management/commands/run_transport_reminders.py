from django.core.management.base import BaseCommand

from apps.tenants.models import School
from apps.transport import services


class Command(BaseCommand):
    help = "Sends escalating 'bus not started' reminders and deletes old location pings. Run every 5 minutes."

    def add_arguments(self, parser):
        parser.add_argument("--keep-days", type=int, default=30)

    def handle(self, *args, **options):
        sent = 0
        for school in School.objects.filter(is_active=True):
            sent += services.run_reminders(school)
        purged = services.purge_old_pings(options["keep_days"])
        self.stdout.write(self.style.SUCCESS(f"{sent} reminder(s) sent, {purged} old ping(s) deleted."))