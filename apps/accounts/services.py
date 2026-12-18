from .models import Role
from .permissions import DEFAULT_ROLES


def create_default_roles(school):
    """Idempotent. Creates missing default roles; never changes existing ones."""
    for code, name, perms in DEFAULT_ROLES:
        Role.all_objects.get_or_create(
            school=school,
            code=code,
            defaults={
                "name": name,
                "permissions": ["*"] if perms == "*" else list(perms),
                "is_system": True,
            },
        )