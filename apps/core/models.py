from django.db import models

from . import tenancy


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantManager(models.Manager):
    """Filters by the current school. Fail-closed: scoped with no school -> empty."""

    def get_queryset(self):
        qs = super().get_queryset()
        if tenancy.is_unscoped():
            return qs
        school = tenancy.get_current_school()
        if school is None:
            return qs.none()
        return qs.filter(school=school)


class TenantModel(TimeStampedModel):
    """Base class for every model that belongs to one school."""

    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="+"
    )

    objects = TenantManager()      # tenant-scoped (default manager)
    all_objects = models.Manager() # unscoped; use only in trusted code

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.school_id is None:
            school = tenancy.get_current_school()
            if school is None:
                raise ValueError(
                    f"Cannot save {self.__class__.__name__} without a school."
                )
            self.school = school
        super().save(*args, **kwargs)