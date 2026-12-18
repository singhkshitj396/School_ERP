from django import forms

from . import services
from .models import Certificate


class IssueForm(forms.Form):
    kind = forms.ChoiceField(choices=Certificate.Kind.choices)
    admission_no = forms.CharField(max_length=30, label="Admission number")
    purpose = forms.CharField(max_length=200, required=False,
                              help_text="Bonafide only: what it is for, e.g. a passport application.")
    conduct = forms.ChoiceField(choices=[("", "---------")] + [(c, c) for c in services.CONDUCT],
                                required=False, help_text="Character and transfer certificates.")
    leaving_date = forms.DateField(required=False, help_text="Transfer certificate only.",
                                   widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    leaving_reason = forms.CharField(max_length=200, required=False, help_text="Transfer certificate only.")
    remarks = forms.CharField(max_length=255, required=False)