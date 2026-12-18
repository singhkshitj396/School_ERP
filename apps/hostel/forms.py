from decimal import Decimal

from django import forms

from apps.attendance import services as attendance_services
from apps.fees.models import FeeHead
from apps.students.models import Student

from . import services
from .models import Allocation, Hostel, Room


class HostelForm(forms.ModelForm):
    class Meta:
        model = Hostel
        fields = ["name", "kind", "warden", "is_active"]

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["warden"].queryset = attendance_services.staff_queryset(school)

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = Hostel.all_objects.filter(school=self.school, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("A hostel with this name already exists.")
        return name

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk:
            open_qs = Allocation.all_objects.filter(
                room__hostel=self.instance, end_date__isnull=True).select_related("student")
            if cleaned.get("is_active") is False and open_qs.exists():
                self.add_error("is_active", "Vacate all residents before deactivating the hostel.")
            kind = cleaned.get("kind")
            if kind and any(not services.gender_ok(kind, a.student.gender) for a in open_qs):
                self.add_error("kind", "A current resident does not fit this hostel type.")
        return cleaned


class RoomForm(forms.ModelForm):
    class Meta:
        model = Room
        fields = ["number", "capacity", "is_active"]

    def __init__(self, *args, hostel, **kwargs):
        super().__init__(*args, **kwargs)
        self.hostel = hostel

    def clean_number(self):
        number = self.cleaned_data["number"].strip()
        clash = Room.all_objects.filter(hostel=self.hostel, number__iexact=number).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("This room number already exists in the hostel.")
        return number

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk:
            used = services.open_count(self.instance)
            capacity = cleaned.get("capacity")
            if capacity is not None and capacity < used:
                self.add_error("capacity", f"{used} resident(s) live here. Vacate some first.")
            if cleaned.get("is_active") is False and used:
                self.add_error("is_active", "Vacate all residents before deactivating the room.")
        return cleaned


class AllocateForm(forms.Form):
    admission_no = forms.CharField(max_length=30, label="Admission number")
    room = forms.ModelChoiceField(queryset=Room.objects.none())

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["room"].queryset = Room.all_objects.filter(
            school=school, is_active=True, hostel__is_active=True).select_related("hostel")


class HostelFeeForm(forms.Form):
    fee_head = forms.ModelChoiceField(queryset=FeeHead.objects.none())
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
    title = forms.CharField(max_length=100, initial="Hostel fees")
    due_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fee_head"].queryset = FeeHead.all_objects.filter(school=school, is_active=True)