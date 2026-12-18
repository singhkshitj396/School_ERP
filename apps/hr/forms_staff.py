import re
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile

from apps.core import uploads

from .models import (
    StaffDocument, StaffFamilyMember, StaffPersonal, StaffProfile, StaffQualification,
)


def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class StaffProfileForm(forms.ModelForm):
    class Meta:
        model = StaffProfile
        fields = ["employee_code", "designation", "department", "joining_date",
                  "basic_salary", "allowances", "deductions", "track_attendance", "photo"]
        widgets = {"joining_date": date_widget()}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_employee_code(self):
        code = self.cleaned_data["employee_code"].strip()
        clash = StaffProfile.all_objects.filter(
            school=self.school, employee_code__iexact=code
        ).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("This employee code is already used.")
        return code

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if isinstance(photo, UploadedFile):
            uploads.validate_upload(
                photo, allowed=uploads.PHOTO_EXTS, max_bytes=uploads.MAX_PHOTO_BYTES)
        return photo


class PersonalForm(forms.ModelForm):
    aadhaar = forms.CharField(required=False, label="Aadhaar number",
                              help_text="Leave blank to keep the stored number.")
    pan = forms.CharField(required=False, label="PAN", help_text="Leave blank to keep the stored number.")
    bank_account = forms.CharField(required=False, label="Bank account number",
                                   help_text="Leave blank to keep the stored number.")
    clear_aadhaar = forms.BooleanField(required=False, label="Remove the stored Aadhaar number")
    clear_pan = forms.BooleanField(required=False, label="Remove the stored PAN")
    clear_account = forms.BooleanField(required=False, label="Remove the stored bank account number")

    class Meta:
        model = StaffPersonal
        fields = ["date_of_birth", "gender", "personal_phone", "personal_email",
                  "current_address", "permanent_address", "emergency_name", "emergency_phone",
                  "bank_holder_name", "bank_name", "bank_ifsc"]
        widgets = {
            "date_of_birth": date_widget(),
            "current_address": forms.Textarea(attrs={"rows": 2}),
            "permanent_address": forms.Textarea(attrs={"rows": 2}),
        }

    def _phone(self, name):
        value = re.sub(r"[\s\-()]", "", self.cleaned_data.get(name, ""))
        if value and not re.fullmatch(r"\+?\d{10,15}", value):
            raise forms.ValidationError("Enter a valid phone number.")
        return value

    def clean_personal_phone(self):
        return self._phone("personal_phone")

    def clean_emergency_phone(self):
        return self._phone("emergency_phone")

    def clean_bank_ifsc(self):
        value = self.cleaned_data.get("bank_ifsc", "").strip().upper()
        if value and not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", value):
            raise forms.ValidationError("Enter a valid IFSC code (for example SBIN0001234).")
        return value

    def clean_aadhaar(self):
        value = re.sub(r"[\s\-]", "", self.cleaned_data.get("aadhaar", ""))
        if value and not re.fullmatch(r"[2-9]\d{11}", value):
            raise forms.ValidationError("Aadhaar must be 12 digits.")
        return value

    def clean_pan(self):
        value = self.cleaned_data.get("pan", "").strip().upper()
        if value and not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", value):
            raise forms.ValidationError("Enter a valid PAN (for example ABCDE1234F).")
        return value

    def clean_bank_account(self):
        value = re.sub(r"[\s\-]", "", self.cleaned_data.get("bank_account", ""))
        if value and not re.fullmatch(r"\d{9,18}", value):
            raise forms.ValidationError("A bank account number has 9 to 18 digits.")
        return value

    def clear_set(self):
        return {name for name in ("aadhaar", "pan", "account")
                if self.cleaned_data.get(f"clear_{name}")}


class QualificationForm(forms.ModelForm):
    class Meta:
        model = StaffQualification
        fields = ["kind", "title", "institution", "year", "details"]

    def clean_year(self):
        year = self.cleaned_data.get("year")
        if year is not None and not 1950 <= year <= date.today().year + 1:
            raise forms.ValidationError("Enter a valid year.")
        return year


class FamilyForm(forms.ModelForm):
    class Meta:
        model = StaffFamilyMember
        fields = ["name", "relation", "phone", "occupation", "is_dependent"]

    def clean_phone(self):
        value = re.sub(r"[\s\-()]", "", self.cleaned_data.get("phone", ""))
        if value and not re.fullmatch(r"\+?\d{10,15}", value):
            raise forms.ValidationError("Enter a valid phone number.")
        return value


class DocumentForm(forms.Form):
    doc_type = forms.ChoiceField(choices=StaffDocument.DocType.choices)
    title = forms.CharField(max_length=150)
    file = forms.FileField()

    content_type = ""

    def clean_file(self):
        upload = self.cleaned_data["file"]
        self.content_type = uploads.validate_upload(
            upload, allowed=uploads.DOCUMENT_EXTS, max_bytes=uploads.MAX_DOCUMENT_BYTES)
        return upload


class SeparateForm(forms.Form):
    status = forms.ChoiceField(
        choices=[c for c in StaffProfile.EmploymentStatus.choices if c[0] != "active"])
    left_on = forms.DateField(widget=date_widget(), label="Last working day")
    reason = forms.CharField(max_length=255)