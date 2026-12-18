from django import forms
from django.utils import timezone
from django.core.files.uploadedfile import UploadedFile

from apps.core import uploads
from apps.academics.models import SchoolClass, Section
from apps.accounts.backends import normalize_phone
from apps.tenants.models import AcademicSession

from . import services
from .models import AdmissionApplication, Enrollment, Student, StudentGuardian

import re

MAX_PHOTO_BYTES = 2 * 1024 * 1024


def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def _check_section(form, cleaned):
    school_class = cleaned.get("school_class")
    section = cleaned.get("section")
    if school_class and section and section.school_class_id != school_class.pk:
        form.add_error("section", "This section does not belong to the selected class.")


class StudentForm(forms.ModelForm):
    admission_no = forms.CharField(
        max_length=30, required=False, help_text="Leave blank to auto-generate."
    )

    class Meta:
        model = Student
        fields = [
            "admission_no", "first_name", "last_name", "date_of_birth", "gender",
            "blood_group", "photo", "address", "admission_date",
        ]
        widgets = {
            "date_of_birth": date_widget(),
            "admission_date": date_widget(),
            "address": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        if self.instance.pk:
            self.fields["admission_no"].required = True
            self.fields["admission_no"].help_text = ""
        else:
            self.fields["admission_date"].initial = timezone.localdate()

    def clean_admission_no(self):
        value = (self.cleaned_data.get("admission_no") or "").strip()
        if value:
            clash = Student.all_objects.filter(
                school=self.school, admission_no__iexact=value
            ).exclude(pk=self.instance.pk)
            if clash.exists():
                raise forms.ValidationError("This admission number is already used.")
        return value

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if isinstance(photo, UploadedFile):
            uploads.validate_upload(
                photo, allowed=uploads.PHOTO_EXTS, max_bytes=uploads.MAX_PHOTO_BYTES)
        return photo


class AdmissionForm(StudentForm):
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.none(), label="Class")
    section = forms.ModelChoiceField(queryset=Section.objects.none())
    roll_number = forms.IntegerField(min_value=1, required=False)

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, school=school, **kwargs)
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)
        self.fields["section"].queryset = (
            Section.all_objects.filter(school=school).select_related("school_class")
        )

    def clean(self):
        cleaned = super().clean()
        _check_section(self, cleaned)
        return cleaned


class EnrollmentForm(forms.ModelForm):
    class Meta:
        model = Enrollment
        fields = ["school_class", "section", "roll_number"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)
        self.fields["section"].queryset = (
            Section.all_objects.filter(school=school).select_related("school_class")
        )

    def clean(self):
        cleaned = super().clean()
        _check_section(self, cleaned)
        return cleaned


class GuardianForm(forms.Form):
    name = forms.CharField(max_length=150)
    relation = forms.ChoiceField(choices=StudentGuardian.Relation.choices)
    phone = forms.CharField(max_length=20)
    email = forms.EmailField(required=False)
    occupation = forms.CharField(max_length=100, required=False)
    is_primary = forms.BooleanField(required=False, label="Primary contact")

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if not re.fullmatch(r"\+?\d{10,15}", phone):
            raise forms.ValidationError("Enter a valid phone number.")
        return phone


class StatusChangeForm(forms.Form):
    new_status = forms.ChoiceField(choices=[])
    effective_date = forms.DateField(widget=date_widget())
    reason = forms.CharField(max_length=255)

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        labels = dict(Student.Status.choices)
        allowed = services.ALLOWED_TRANSITIONS.get(student.status, set())
        self.fields["new_status"].choices = [(s, labels[s]) for s in sorted(allowed)]
        self.fields["effective_date"].initial = timezone.localdate()


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = AdmissionApplication
        fields = [
            "applicant_first_name", "applicant_last_name", "date_of_birth", "gender",
            "class_applied", "guardian_name", "guardian_relation", "guardian_phone",
            "guardian_email", "previous_school", "notes",
        ]
        widgets = {
            "date_of_birth": date_widget(),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["class_applied"].queryset = SchoolClass.all_objects.filter(school=school)

    def clean_guardian_phone(self):
        phone = normalize_phone(self.cleaned_data["guardian_phone"])
        if not re.fullmatch(r"\+?\d{10,15}", phone):
            raise forms.ValidationError("Enter a valid phone number.")
        return phone


class ConvertForm(forms.Form):
    section = forms.ModelChoiceField(queryset=Section.objects.none())
    roll_number = forms.IntegerField(min_value=1, required=False)

    def __init__(self, *args, application, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["section"].queryset = Section.all_objects.filter(
            school=application.school, school_class=application.class_applied
        ).select_related("school_class")


class PromoteForm(forms.Form):
    from_session = forms.ModelChoiceField(queryset=AcademicSession.objects.none())
    from_class = forms.ModelChoiceField(queryset=SchoolClass.objects.none())
    to_session = forms.ModelChoiceField(queryset=AcademicSession.objects.none())
    to_class = forms.ModelChoiceField(queryset=SchoolClass.objects.none())
    to_section = forms.ModelChoiceField(queryset=Section.objects.none())

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        sessions = AcademicSession.all_objects.filter(school=school)
        classes = SchoolClass.all_objects.filter(school=school)
        self.fields["from_session"].queryset = sessions
        self.fields["to_session"].queryset = sessions
        self.fields["from_class"].queryset = classes
        self.fields["to_class"].queryset = classes
        self.fields["to_section"].queryset = (
            Section.all_objects.filter(school=school).select_related("school_class")
        )

    def clean(self):
        cleaned = super().clean()
        to_class, to_section = cleaned.get("to_class"), cleaned.get("to_section")
        if to_class and to_section and to_section.school_class_id != to_class.pk:
            self.add_error("to_section", "This section does not belong to the target class.")
        if cleaned.get("from_session") and cleaned.get("to_session"):
            if cleaned["from_session"].pk == cleaned["to_session"].pk:
                self.add_error("to_session", "Choose a different session than the source.")
        return cleaned