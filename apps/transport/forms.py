from django import forms

from .models import Route, Stop, Vehicle
from .services import driver_queryset


def date_widget():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ["reg_no", "capacity", "insurance_expiry", "fitness_expiry", "permit_expiry", "puc_expiry", "is_active"]
        widgets = {f: date_widget() for f in ("insurance_expiry", "fitness_expiry", "permit_expiry", "puc_expiry")}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_reg_no(self):
        value = self.cleaned_data["reg_no"].strip().upper()
        clash = Vehicle.all_objects.filter(school=self.school, reg_no__iexact=value).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("This registration number already exists.")
        return value


class RouteForm(forms.ModelForm):
    class Meta:
        model = Route
        fields = ["name", "vehicle", "driver", "is_active"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["vehicle"].queryset = Vehicle.all_objects.filter(school=school, is_active=True)
        self.fields["driver"].queryset = driver_queryset(school)

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        clash = Route.all_objects.filter(school=self.school, name__iexact=value).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("A route with this name already exists.")
        return value


class StopForm(forms.ModelForm):
    class Meta:
        model = Stop
        fields = ["name", "order", "planned_time"]
        widgets = {"planned_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def __init__(self, *args, route, **kwargs):
        super().__init__(*args, **kwargs)
        self.route = route

    def clean_order(self):
        value = self.cleaned_data["order"]
        if Stop.all_objects.filter(route=self.route, order=value).exists():
            raise forms.ValidationError("This stop number is already used on the route.")
        return value