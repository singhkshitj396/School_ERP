from .models import School


def school_branding(request):
    school = getattr(request, "school", None)
    user = getattr(request, "user", None)
    context = {
        "current_school": school,
        "brand_name": school.display_name if school else "School ERP Enterprise",
        "brand_color": school.primary_color if school and school.primary_color else "",
        "theme_default": school.default_theme if school else "royal-blue",
        "all_schools": [],
    }
    if user is not None and user.is_authenticated and user.is_superuser:
        context["all_schools"] = School.objects.filter(is_active=True).order_by("name")
    return context