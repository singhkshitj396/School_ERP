from django import forms

from apps.attendance import services as attendance_services

from .models import Asset, Item


class ItemForm(forms.ModelForm):
    opening_stock = forms.IntegerField(min_value=0, max_value=10_000_000, required=False,
                                       help_text="Stock already on the shelf (optional).")

    class Meta:
        model = Item
        fields = ["name", "code", "category", "unit", "reorder_level", "is_active"]

    def __init__(self, *args, school, creating=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        if not creating:
            del self.fields["opening_stock"]

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        clash = Item.all_objects.filter(school=self.school, code__iexact=code).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("This item code already exists.")
        return code

    def clean_opening_stock(self):
        return self.cleaned_data.get("opening_stock") or 0


class AssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = ["name", "category", "location", "purchase_date", "cost", "note"]
        widgets = {"purchase_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school

    def clean_purchase_date(self):
        day = self.cleaned_data.get("purchase_date")
        if day and day > attendance_services.local_today(self.school):
            raise forms.ValidationError("The purchase date cannot be in the future.")
        return day