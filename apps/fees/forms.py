from decimal import Decimal

from django import forms

from apps.academics.models import SchoolClass
from apps.students.models import Student
from apps.tenants.models import AcademicSession

from .models import Concession, FeeHead, FeeSettings, FeeStructure, Payment


def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class FeeHeadForm(forms.ModelForm):
    class Meta:
        model = FeeHead
        fields = ["name"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if FeeHead.all_objects.filter(school=self.school, name__iexact=name).exists():
            raise forms.ValidationError("A fee head with this name already exists.")
        return name


class FeeStructureForm(forms.ModelForm):
    class Meta:
        model = FeeStructure
        fields = ["session", "school_class", "fee_head", "amount"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].queryset = AcademicSession.all_objects.filter(school=school)
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)
        self.fields["fee_head"].queryset = FeeHead.all_objects.filter(school=school, is_active=True)

    def clean(self):
        cleaned = super().clean()
        session, school_class = cleaned.get("session"), cleaned.get("school_class")
        head = cleaned.get("fee_head")
        if session and school_class and head and FeeStructure.all_objects.filter(
            session=session, school_class=school_class, fee_head=head
        ).exists():
            self.add_error("fee_head", "This fee is already set for the class and session.")
        return cleaned


class ConcessionForm(forms.Form):
    admission_no = forms.CharField(max_length=30)
    session = forms.ModelChoiceField(queryset=AcademicSession.objects.none())
    fee_head = forms.ModelChoiceField(queryset=FeeHead.objects.none())
    kind = forms.ChoiceField(choices=Concession.Kind.choices)
    value = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
    reason = forms.CharField(max_length=200)

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.student = None
        self.fields["session"].queryset = AcademicSession.all_objects.filter(school=school)
        self.fields["fee_head"].queryset = FeeHead.all_objects.filter(school=school, is_active=True)

    def clean_admission_no(self):
        value = self.cleaned_data["admission_no"].strip()
        student = Student.all_objects.filter(school=self.school, admission_no__iexact=value).first()
        if student is None:
            raise forms.ValidationError("No student with this admission number.")
        self.student = student
        return value

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("kind") == "percent" and cleaned.get("value") is not None:
            if cleaned["value"] > 100:
                self.add_error("value", "A percentage cannot exceed 100.")
        if self.student and cleaned.get("session") and cleaned.get("fee_head"):
            if Concession.all_objects.filter(
                student=self.student, session=cleaned["session"], fee_head=cleaned["fee_head"]
            ).exists():
                self.add_error(None, "This student already has a concession for that fee and session.")
        return cleaned


class GenerateForm(forms.Form):
    session = forms.ModelChoiceField(queryset=AcademicSession.objects.none())
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.none(), label="Class")
    fee_heads = forms.ModelMultipleChoiceField(
        queryset=FeeHead.objects.none(), widget=forms.CheckboxSelectMultiple
    )
    title = forms.CharField(max_length=100, initial="Term 1 fees")
    due_date = forms.DateField(widget=date_widget())

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].queryset = AcademicSession.all_objects.filter(school=school)
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)
        self.fields["fee_heads"].queryset = FeeHead.all_objects.filter(school=school, is_active=True)


class PaymentForm(forms.Form):
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = forms.ChoiceField(
        choices=[(v, l) for v, l in Payment.Method.choices if v != "online"]
    )
    reference = forms.CharField(max_length=100, required=False)
    paid_on = forms.DateField(required=False, widget=date_widget())


class SettingsForm(forms.ModelForm):
    class Meta:
        model = FeeSettings
        fields = ["late_fee_per_day", "grace_days", "max_late_fee"]