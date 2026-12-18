from django.core.management.base import BaseCommand

from apps.accounts.models import Role
from apps.accounts.permissions import DEFAULT_ROLES
from apps.accounts.services import create_default_roles
from apps.tenants.models import School


class Command(BaseCommand):
    help = (
        "Creates missing default roles and adds newly introduced default permissions to "
        "SYSTEM roles. Additive only. It re-adds a default permission an admin removed on purpose."
    )

    def handle(self, *args, **options):
        for school in School.objects.all():
            create_default_roles(school)
        defaults = {code: perms for code, _name, perms in DEFAULT_ROLES}
        changed = 0
        for role in Role.all_objects.filter(is_system=True):
            wanted = defaults.get(role.code)
            if wanted is None or wanted == "*" or "*" in role.permissions:
                continue
            missing = set(wanted) - set(role.permissions)
            if missing:
                role.permissions = sorted(set(role.permissions) | missing)
                role.save(update_fields=["permissions", "updated_at"])
                changed += 1
        self.stdout.write(self.style.SUCCESS(f"Updated {changed} role(s)."))