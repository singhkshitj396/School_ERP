from django import forms

from apps.tenants.models import School, SubscriptionPlan

from . import services


class GenerateForm(forms.Form):
    plan = forms.ModelChoiceField(queryset=SubscriptionPlan.objects.none())
    duration_days = forms.IntegerField(min_value=1, max_value=services.MAX_DAYS, initial=365,
                                       label="Days of subscription")
    quantity = forms.IntegerField(min_value=1, max_value=services.MAX_COUNT, initial=1, label="Number of keys")
    school = forms.ModelChoiceField(queryset=School.objects.none(), required=False, empty_label="Any school",
                                    help_text="Tie the key to one school, or leave it open.")
    redeem_by = forms.DateField(required=False, label="Redeem by (optional)",
                                widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    note = forms.CharField(max_length=255, required=False, help_text="For your records, e.g. the invoice number.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = SubscriptionPlan.objects.filter(is_active=True)
        self.fields["school"].queryset = School.objects.filter(is_active=True).order_by("name")


class RedeemForm(forms.Form):
    key = forms.CharField(max_length=60, label="License key",
                          widget=forms.TextInput(attrs={"placeholder": "ERP-XXXX-XXXX-XXXX-XXXX-XXXX",
                                                        "autocomplete": "off"}))