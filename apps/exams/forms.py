from django import forms

from apps.academics.models import SchoolClass, Subject
from apps.tenants.models import AcademicSession

from .models import Exam, ExamSubject, GradeBand


def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class GradeBandForm(forms.ModelForm):
    class Meta:
        model = GradeBand
        fields = ["grade", "min_percent", "remark"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_grade(self):
        grade = self.cleaned_data["grade"].strip()
        if GradeBand.all_objects.filter(school=self.school, grade__iexact=grade).exists():
            raise forms.ValidationError("This grade already exists.")
        return grade

    def clean_min_percent(self):
        value = self.cleaned_data["min_percent"]
        if GradeBand.all_objects.filter(school=self.school, min_percent=value).exists():
            raise forms.ValidationError("Another grade already starts at this percentage.")
        return value


class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = ["name", "session", "start_date", "end_date"]
        widgets = {"start_date": date_widget(), "end_date": date_widget()}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["session"].queryset = AcademicSession.all_objects.filter(school=school)

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("name") or "").strip()
        session = cleaned.get("session")
        if name and session and Exam.all_objects.filter(
            school=self.school, session=session, name__iexact=name
        ).exists():
            self.add_error("name", "An exam with this name already exists in the session.")
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date cannot be before the start date.")
        cleaned["name"] = name
        return cleaned


class ExamSubjectForm(forms.ModelForm):
    class Meta:
        model = ExamSubject
        fields = ["school_class", "subject", "max_marks", "pass_marks"]

    def __init__(self, *args, school, exam, **kwargs):
        super().__init__(*args, **kwargs)
        self.exam = exam
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)
        self.fields["subject"].queryset = Subject.all_objects.filter(school=school, is_active=True)

    def clean(self):
        cleaned = super().clean()
        school_class, subject = cleaned.get("school_class"), cleaned.get("subject")
        max_marks, pass_marks = cleaned.get("max_marks"), cleaned.get("pass_marks")
        if school_class and subject and ExamSubject.all_objects.filter(
            exam=self.exam, school_class=school_class, subject=subject
        ).exists():
            self.add_error("subject", "This subject is already added for the class.")
        if max_marks is not None and pass_marks is not None and pass_marks > max_marks:
            self.add_error("pass_marks", "Pass marks cannot exceed maximum marks.")
        return cleaned