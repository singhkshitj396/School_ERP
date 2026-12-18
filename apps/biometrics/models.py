from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class RegisteredDevice(TenantModel):
    """A school-controlled gate kiosk. Only a hash of its secret token is stored."""

    name = models.CharField(max_length=100)
    token_hash = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# class FaceTemplate(TenantModel):
#     """An encrypted face embedding. No photo is stored."""

#     user = models.ForeignKey(
#         settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="face_templates"
#     )
#     embedding_enc = models.TextField()
#     dimension = models.PositiveSmallIntegerField()
#     model_name = models.CharField(max_length=50)
#     consent_given_at = models.DateTimeField()
#     recorded_by = models.ForeignKey(
#         settings.AUTH_USER_MODEL, null=True, blank=True,
#         on_delete=models.SET_NULL, related_name="+",
#     )
#     is_active = models.BooleanField(default=True)

#     class Meta:
#         ordering = ["user_id", "id"]

#     def save(self, *args, **kwargs):
#         if self.school_id and self.user.school_id != self.school_id:
#             raise ValueError("The user must belong to the same school.")
#         super().save(*args, **kwargs)

class FaceTemplate(TenantModel):
    """An encrypted face embedding of a staff member or a student. No photo is stored."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
        related_name="face_templates",
    )
    student = models.ForeignKey(
        "students.Student", null=True, blank=True, on_delete=models.CASCADE,
        related_name="face_templates",
    )
    embedding_enc = models.TextField()
    dimension = models.PositiveSmallIntegerField()
    model_name = models.CharField(max_length=50)
    consent_given_at = models.DateTimeField()
    consent_note = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["user_id", "student_id", "id"]

    def save(self, *args, **kwargs):
        if bool(self.user_id) == bool(self.student_id):
            raise ValueError("A face template belongs to exactly one person (user or student).")
        if self.school_id:
            owner_school = self.user.school_id if self.user_id else self.student.school_id
            if owner_school != self.school_id:
                raise ValueError("The person must belong to the same school.")
        super().save(*args, **kwargs)