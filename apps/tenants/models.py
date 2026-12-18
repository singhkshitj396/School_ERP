import zoneinfo

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import TenantModel, TimeStampedModel


def validate_timezone(value):
    if value not in zoneinfo.available_timezones():
        raise ValidationError(f"'{value}' is not a valid IANA timezone.")


hex_color_validator = RegexValidator(
    r"^#[0-9a-fA-F]{6}$", "Enter a colour like #1d4ed8."
)


class SubscriptionPlan(TimeStampedModel):
    name = models.CharField(max_length=100)
    code = models.SlugField(unique=True)
    max_students = models.PositiveIntegerField()
    max_staff = models.PositiveIntegerField()
    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["price_monthly", "name"]

    def __str__(self):
        return self.name


class School(TimeStampedModel):
    THEME_CHOICES = [
        ("royal-blue", "Royal Blue"),
        ("midnight-dark", "Midnight Dark"),
        ("emerald-glass", "Emerald Glass"),
        ("cyber-cyan", "Cyber Cyan"),
    ]

    name = models.CharField(max_length=200)
    code = models.SlugField(unique=True, help_text="Short unique code, e.g. 'dps-chunar'.")
    plan = models.ForeignKey(
        SubscriptionPlan, on_delete=models.PROTECT, related_name="schools"
    )
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    pincode = models.CharField(max_length=10, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)

    timezone = models.CharField(
        max_length=64, default="Asia/Kolkata", validators=[validate_timezone]
    )

    # white-label
    logo = models.ImageField(upload_to="school_logos/", blank=True)
    app_name = models.CharField(max_length=100, blank=True)
    primary_color = models.CharField(
        max_length=7, blank=True, validators=[hex_color_validator]
    )
    default_theme = models.CharField(
        max_length=20, choices=THEME_CHOICES, default="royal-blue"
    )

    is_active = models.BooleanField(default=True)
    subscription_start = models.DateField(null=True, blank=True)
    subscription_end = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def display_name(self):
        return self.app_name or self.name

    @property
    def is_subscription_valid(self):
        if not self.is_active:
            return False
        if self.subscription_end is None:
            return True
        return self.subscription_end >= timezone.localdate()

    @property
    def current_session(self):
        return AcademicSession.all_objects.filter(school=self, is_current=True).first()


class SchoolSettings(TimeStampedModel):
    school = models.OneToOneField(School, on_delete=models.CASCADE, related_name="settings")
    default_language = models.CharField(max_length=10, default="en")
    currency_symbol = models.CharField(max_length=5, default="₹")
    date_format = models.CharField(max_length=20, default="d/m/Y")

    class Meta:
        verbose_name_plural = "school settings"

    def __str__(self):
        return f"Settings for {self.school}"


class AcademicSession(TenantModel):
    name = models.CharField(max_length=20, help_text="e.g. 2026-27")
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ["-start_date"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_session_name_per_school"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError("End date must be after start date.")

    def save(self, *args, **kwargs):
        with transaction.atomic():
            super().save(*args, **kwargs)  # resolves self.school
            if self.is_current:
                AcademicSession.all_objects.filter(school_id=self.school_id).exclude(
                    pk=self.pk
                ).update(is_current=False)