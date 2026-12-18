from apps.core import tenancy

from .models import School

SESSION_KEY = "active_school_id"


class TenantMiddleware:
    """
    Resolves the active school for each request.
    - Anonymous user            -> scoped, no school (sees nothing)
    - Normal user               -> their own school (if active)
    - Superuser, none selected  -> unscoped (sees all schools)
    - Superuser, school chosen  -> scoped to that school
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        school, unscoped = self._resolve(request)
        request.school = school
        tokens = tenancy.activate(school, unscoped)
        try:
            return self.get_response(request)
        finally:
            tenancy.deactivate(tokens)

    @staticmethod
    def _resolve(request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return None, False

        if user.is_superuser:
            school_id = request.session.get(SESSION_KEY)
            if school_id:
                school = School.objects.filter(pk=school_id, is_active=True).first()
                if school:
                    return school, False
            return None, True

        school = user.school
        if school is not None and school.is_active:
            return school, False
        return None, False