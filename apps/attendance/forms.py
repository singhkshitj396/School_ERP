from django import forms

from apps.accounts.models import User

from .models import AttendancePunch, AttendanceSettings, CampusZone
from .services import staff_queryset


def time_widget():
    return forms.TimeInput(attrs={"type": "time"}, format="%H:%M")


class ZoneForm(forms.ModelForm):
    class Meta:
        model = CampusZone
        fields = ["name", "latitude", "longitude", "radius_m", "is_active"]


class SettingsForm(forms.ModelForm):
    class Meta:
        model = AttendanceSettings
        fields = ["geofence_mode", "max_accuracy_m", "duplicate_window_seconds",
                  "late_after", "half_day_hours"]
        widgets = {"late_after": time_widget()}


class ManualPunchForm(forms.Form):
    user = forms.ModelChoiceField(queryset=User.objects.none(), label="Staff member")
    punch_type = forms.ChoiceField(choices=AttendancePunch.PunchType.choices)
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    time = forms.TimeField(widget=time_widget())
    reason = forms.CharField(max_length=255)

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = staff_queryset(school)