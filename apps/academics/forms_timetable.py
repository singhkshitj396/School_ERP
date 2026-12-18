from django import forms

from apps.accounts.models import User

from .models import Period, Subject, SubjectAssignment
from .services import teacher_queryset


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ["name", "code"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if Subject.all_objects.filter(school=self.school, code__iexact=code).exists():
            raise forms.ValidationError("A subject with this code already exists.")
        return code


class AssignmentForm(forms.Form):
    subject = forms.ModelChoiceField(queryset=Subject.objects.none())
    teacher = forms.ModelChoiceField(queryset=User.objects.none(), required=False)

    def __init__(self, *args, school, section, **kwargs):
        super().__init__(*args, **kwargs)
        self.section = section
        self.fields["subject"].queryset = Subject.all_objects.filter(school=school, is_active=True)
        self.fields["teacher"].queryset = teacher_queryset(school)

    def clean_subject(self):
        subject = self.cleaned_data["subject"]
        if SubjectAssignment.all_objects.filter(section=self.section, subject=subject).exists():
            raise forms.ValidationError("This subject is already assigned to the section.")
        return subject


def time_widget():
    return forms.TimeInput(attrs={"type": "time"}, format="%H:%M")


class PeriodForm(forms.ModelForm):
    class Meta:
        model = Period
        fields = ["name", "order", "start_time", "end_time", "is_break"]
        widgets = {"start_time": time_widget(), "end_time": time_widget()}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if Period.all_objects.filter(school=self.school, name__iexact=name).exists():
            raise forms.ValidationError("A period with this name already exists.")
        return name

    def clean_order(self):
        order = self.cleaned_data["order"]
        if Period.all_objects.filter(school=self.school, order=order).exists():
            raise forms.ValidationError("This order number is already used.")
        return order

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_time"), cleaned.get("end_time")
        if start and end:
            if end <= start:
                self.add_error("end_time", "End time must be after start time.")
            else:
                overlap = Period.all_objects.filter(
                    school=self.school, start_time__lt=end, end_time__gt=start
                ).first()
                if overlap:
                    self.add_error(None, f"This time range overlaps with '{overlap.name}'.")
        return cleaned