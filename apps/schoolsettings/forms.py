from django import forms

from apps.tenants.models import School

MAX_LOGO_BYTES = 1_000_000
MAX_LOGO_SIDE = 2000
LOGO_FORMATS = {"PNG", "JPEG", "WEBP"}


class SchoolProfileForm(forms.ModelForm):
    class Meta:
        model = School
        fields = ["app_name", "address", "city", "state", "pincode", "phone", "email",
                  "timezone", "logo", "primary_color", "default_theme"]
        labels = {
            "app_name": "Name shown in the app and on printouts (optional)",
            "primary_color": "Brand colour, e.g. #1d4ed8 (optional)",
            "default_theme": "Default theme",
        }
        help_texts = {"timezone": "e.g. Asia/Kolkata. Changing it changes where each day starts and ends."}

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and hasattr(logo, "image"):        # a newly uploaded file
            if logo.size > MAX_LOGO_BYTES:
                raise forms.ValidationError("The logo can be at most 1 MB.")
            if logo.image.format not in LOGO_FORMATS:
                raise forms.ValidationError("Use a PNG, JPEG or WEBP image.")
            if max(logo.image.size) > MAX_LOGO_SIDE:
                raise forms.ValidationError(f"The logo can be at most {MAX_LOGO_SIDE} pixels wide or high.")
        return logo