from django.conf import settings
from django.db import models
from django.core.validators import RegexValidator  
from apps.core.models import TenantModel, TimeStampedModel
from apps.core.models import TenantModel


class IDCard(TenantModel):
    class Kind(models.TextChoices):
        STUDENT = "student", "Student"
        STAFF = "staff", "Staff"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    student = models.ForeignKey(
        "students.Student", null=True, blank=True, on_delete=models.PROTECT, related_name="id_cards"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="id_cards",
    )
    token = models.CharField(max_length=64, unique=True)
    issued_on = models.DateField()
    valid_until = models.DateField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["school", "kind", "revoked_at"])]

    def __str__(self):
        return self.card_no

    @property
    def card_no(self):
        return f"C{self.pk:06d}" if self.pk else "C------"

    def status_on(self, today):
        if self.revoked_at is not None:
            return "revoked"
        if today > self.valid_until:
            return "expired"
        return "valid"

    def save(self, *args, **kwargs):
        if bool(self.student_id) == bool(self.user_id):
            raise ValueError("A card belongs to exactly one person.")
        if (self.kind == self.Kind.STUDENT) != bool(self.student_id):
            raise ValueError("The card type does not match the person.")
        if self.school_id:
            person_school = self.student.school_id if self.student_id else self.user.school_id
            if person_school != self.school_id:
                raise ValueError("The person must belong to the same school.")
        super().save(*args, **kwargs)

DEFAULT_STUDENT_FIELDS = "class,adm_no,gender_age,blood_group,phone,emergency"
DEFAULT_STAFF_FIELDS = "emp_code,department,joined,gender_age,phone,emergency"


class CardDesign(TimeStampedModel):
    class Orientation(models.TextChoices):
        LANDSCAPE = "landscape", "Landscape (85.6 x 54 mm)"
        PORTRAIT = "portrait", "Portrait (54 x 85.6 mm)"

    class PhotoShape(models.TextChoices):
        RECT = "rect", "Rectangle"
        ROUNDED = "rounded", "Rounded corners"
        CIRCLE = "circle", "Circle"

    class FontSize(models.TextChoices):
        SMALL = "small", "Small"
        NORMAL = "normal", "Normal"
        LARGE = "large", "Large"

    school = models.OneToOneField("tenants.School", on_delete=models.CASCADE, related_name="card_design")
    orientation = models.CharField(max_length=10, choices=Orientation.choices, default=Orientation.LANDSCAPE)
    photo_shape = models.CharField(max_length=10, choices=PhotoShape.choices, default=PhotoShape.RECT)
    font_size = models.CharField(max_length=10, choices=FontSize.choices, default=FontSize.NORMAL)
    header_color = models.CharField(
        max_length=7, blank=True,
        validators=[RegexValidator(r"^#[0-9a-fA-F]{6}$", "Use a colour like #1d4ed8.")],
        help_text="Leave empty to use the school colour.")
    student_fields = models.CharField(max_length=200, default=DEFAULT_STUDENT_FIELDS)
    staff_fields = models.CharField(max_length=200, default=DEFAULT_STAFF_FIELDS)
    show_school_contact_on_back = models.BooleanField(default=True)
    footer_text = models.CharField(max_length=120, blank=True, default="If found, please return it to the school.")
    authority_label = models.CharField(
        max_length=60, blank=True, help_text="Shows a signature line with this title on the back, e.g. Principal.")

    class Meta:
        verbose_name_plural = "card designs"

    def __str__(self):
        return f"Card design of {self.school}"