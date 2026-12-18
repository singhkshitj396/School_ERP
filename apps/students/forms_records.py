from django import forms
from django.core.files.uploadedfile import UploadedFile

from apps.core import idnumbers, uploads

from .models import GuardianPersonal, StudentPersonal


def _check_photo(photo):
    if isinstance(photo, UploadedFile):
        uploads.validate_upload(photo, allowed=uploads.PHOTO_EXTS, max_bytes=uploads.MAX_PHOTO_BYTES)
    return photo


class StudentPersonalForm(forms.ModelForm):
    aadhaar = forms.CharField(required=False, label="Aadhaar number (optional)",
                              help_text="Leave blank to keep the stored number.")
    pan = forms.CharField(required=False, label="PAN (optional)",
                          help_text="Leave blank to keep the stored number.")
    clear_aadhaar = forms.BooleanField(required=False, label="Remove the stored Aadhaar number")
    clear_pan = forms.BooleanField(required=False, label="Remove the stored PAN")

    class Meta:
        model = StudentPersonal
        fields = ["religion", "category", "nationality", "previous_school", "medical_notes"]

    def clean_aadhaar(self):
        return idnumbers.clean_aadhaar_value(self.cleaned_data.get("aadhaar"))

    def clean_pan(self):
        return idnumbers.clean_pan_value(self.cleaned_data.get("pan"))

    def clear_set(self):
        return {n for n in ("aadhaar", "pan") if self.cleaned_data.get(f"clear_{n}")}


class GuardianPersonalForm(forms.ModelForm):
    name = forms.CharField(max_length=150)
    email = forms.EmailField(required=False)
    occupation = forms.CharField(max_length=100, required=False)
    aadhaar = forms.CharField(required=False, label="Aadhaar number (optional)",
                              help_text="Leave blank to keep the stored number.")
    pan = forms.CharField(required=False, label="PAN (optional)",
                          help_text="Leave blank to keep the stored number.")
    clear_aadhaar = forms.BooleanField(required=False, label="Remove the stored Aadhaar number")
    clear_pan = forms.BooleanField(required=False, label="Remove the stored PAN")

    class Meta:
        model = GuardianPersonal
        fields = ["education", "annual_income", "address", "photo"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}

    field_order = ["name", "email", "occupation", "education", "annual_income", "address",
                   "photo", "aadhaar", "pan", "clear_aadhaar", "clear_pan"]

    def __init__(self, *args, guardian, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].initial = guardian.name
        self.fields["email"].initial = guardian.email
        self.fields["occupation"].initial = guardian.occupation

    def clean_photo(self):
        return _check_photo(self.cleaned_data.get("photo"))

    def clean_aadhaar(self):
        return idnumbers.clean_aadhaar_value(self.cleaned_data.get("aadhaar"))

    def clean_pan(self):
        return idnumbers.clean_pan_value(self.cleaned_data.get("pan"))

    def clear_set(self):
        return {n for n in ("aadhaar", "pan") if self.cleaned_data.get(f"clear_{n}")}


class DocumentForm(forms.Form):
    doc_type = forms.ChoiceField(choices=())
    title = forms.CharField(max_length=150)
    file = forms.FileField()

    content_type = ""

    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["doc_type"].choices = choices

    def clean_file(self):
        upload = self.cleaned_data["file"]
        self.content_type = uploads.validate_upload(
            upload, allowed=uploads.DOCUMENT_EXTS, max_bytes=uploads.MAX_DOCUMENT_BYTES)
        return upload