from django.core.management.base import BaseCommand, CommandError

from apps.core import prodcheck


class Command(BaseCommand):
    help = "Checks the settings for a live (production) server. Changes nothing."

    def handle(self, *args, **options):
        results = prodcheck.run_checks()
        styles = {prodcheck.OK: self.style.SUCCESS, prodcheck.WARN: self.style.WARNING, prodcheck.FAIL: self.style.ERROR}
        for _check_id, level, text in results:
            self.stdout.write(styles[level](f"[{level}] ") + text)
        fails = sum(1 for _i, level, _t in results if level == prodcheck.FAIL)
        warns = sum(1 for _i, level, _t in results if level == prodcheck.WARN)
        self.stdout.write(f"\n{fails} failure(s), {warns} warning(s).")
        if fails:
            raise CommandError("Fix the failures before going live.")