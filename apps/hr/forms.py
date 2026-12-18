from django import forms
from decimal import Decimal
from .models import Holiday, LeaveType, PayrollSettings, SalaryRevision, StaffProfile 
from . import services

def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class StaffProfileForm(forms.ModelForm):
    hra = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False, label="HRA")
    da = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False, label="DA")
    ta = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False, label="TA")
    tds = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False,
                             label="TDS per month (enter the amount)")
    professional_tax = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False,
                                          label="Professional tax per month")

    def clean(self):
        cleaned = super().clean()
        for name in ("hra", "da", "ta", "tds", "professional_tax"):
            if cleaned.get(name) is None:
                cleaned[name] = Decimal("0.00")
        return cleaned

    class Meta:
        model = StaffProfile
        fields = ["employee_code", "designation", "department", "joining_date",
                  "basic_salary", "hra", "da", "ta", "allowances", "deductions", "tds",
                  "professional_tax", "pf_applicable", "esi_applicable",
                  "track_attendance", "photo"]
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


class HolidayForm(forms.ModelForm):
    class Meta:
        model = Holiday
        fields = ["date", "name"]
        widgets = {"date": date_widget()}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_date(self):
        day = self.cleaned_data["date"]
        if Holiday.all_objects.filter(school=self.school, date=day).exists():
            raise forms.ValidationError("A holiday already exists on this date.")
        return day


class LeaveTypeForm(forms.ModelForm):
    class Meta:
        model = LeaveType
        fields = ["name", "days_per_year", "is_paid"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if LeaveType.all_objects.filter(school=self.school, name__iexact=name).exists():
            raise forms.ValidationError("A leave type with this name already exists.")
        return name


class LeaveApplyForm(forms.Form):
    leave_type = forms.ModelChoiceField(queryset=LeaveType.objects.none())
    start_date = forms.DateField(widget=date_widget())
    end_date = forms.DateField(widget=date_widget())
    reason = forms.CharField(max_length=255)
    half_day = forms.BooleanField(required=False, label="Half day (single date only)")

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["leave_type"].queryset = LeaveType.all_objects.filter(school=school)


class MarkPaidForm(forms.Form):
    paid_on = forms.DateField(required=False, widget=date_widget())
    reference = forms.CharField(max_length=100, required=False)

WEEKDAYS = [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"),
            ("4", "Friday"), ("5", "Saturday"), ("6", "Sunday")]


class PayrollSettingsForm(forms.ModelForm):
    weekly_off = forms.MultipleChoiceField(
        choices=WEEKDAYS, widget=forms.CheckboxSelectMultiple, required=False, label="Weekly off days")

    class Meta:
        model = PayrollSettings
        fields = ["pf_rate", "employer_pf_rate", "pf_use_ceiling", "pf_wage_ceiling",
                  "esi_rate", "employer_esi_rate", "esi_wage_ceiling"]
        labels = {
            "pf_rate": "PF employee rate (%)", "employer_pf_rate": "PF employer rate (%)",
            "pf_use_ceiling": "Apply the PF wage ceiling", "pf_wage_ceiling": "PF wage ceiling per month",
            "esi_rate": "ESI employee rate (%)", "employer_esi_rate": "ESI employer rate (%)",
            "esi_wage_ceiling": "ESI gross pay limit per month",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["weekly_off"] = [str(d) for d in services.weekly_offs(self.instance.school)]

    def clean_weekly_off(self):
        values = self.cleaned_data["weekly_off"]
        if len(values) >= 7:
            raise forms.ValidationError("At least one day of the week must be a working day.")
        return values

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.weekly_off_days = ",".join(sorted(self.cleaned_data["weekly_off"], key=int))
        if commit:
            obj.save()
        return obj


class SalaryRevisionForm(forms.ModelForm):
    class Meta:
        model = SalaryRevision
        fields = ["effective_from", "basic_salary", "hra", "da", "ta", "allowances",
                  "deductions", "tds", "professional_tax", "note"]
        widgets = {"effective_from": date_widget()}

    def __init__(self, *args, user, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.user, self.school = user, school

    def clean_effective_from(self):
        day = self.cleaned_data["effective_from"]
        if SalaryRevision.all_objects.filter(school=self.school, user=self.user, effective_from=day).exists():
            raise forms.ValidationError("A salary change already starts on this date.")
        profile = StaffProfile.all_objects.filter(user=self.user).first()
        if profile is not None and day < profile.joining_date:
            raise forms.ValidationError("A salary change cannot start before the joining date.")
        return day