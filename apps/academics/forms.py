from django import forms

from apps.tenants.models import AcademicSession

from .models import SchoolClass, Section


class SchoolClassForm(forms.ModelForm):
    class Meta:
        model = SchoolClass
        fields = ["name", "display_order"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if SchoolClass.all_objects.filter(school=self.school, name__iexact=name).exists():
            raise forms.ValidationError("A class with this name already exists.")
        return name


class SectionForm(forms.ModelForm):
    class Meta:
        model = Section
        fields = ["school_class", "name"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)

    def clean(self):
        cleaned = super().clean()
        school_class = cleaned.get("school_class")
        name = (cleaned.get("name") or "").strip()
        if school_class and name:
            if Section.all_objects.filter(school_class=school_class, name__iexact=name).exists():
                self.add_error("name", "This section already exists in the class.")
            cleaned["name"] = name
        return cleaned


class AcademicSessionForm(forms.ModelForm):
    class Meta:
        model = AcademicSession
        fields = ["name", "start_date", "end_date", "is_current"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "end_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if AcademicSession.all_objects.filter(school=self.school, name__iexact=name).exists():
            raise forms.ValidationError("A session with this name already exists.")
        return name