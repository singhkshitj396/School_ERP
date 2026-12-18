from django import forms

from . import services
from .models import CardDesign


class DesignForm(forms.ModelForm):
    student_pick = forms.MultipleChoiceField(
        choices=services.STUDENT_FIELDS, widget=forms.CheckboxSelectMultiple,
        label="Student card: fields on the front")
    staff_pick = forms.MultipleChoiceField(
        choices=services.STAFF_FIELDS, widget=forms.CheckboxSelectMultiple,
        label="Staff card: fields on the front")

    class Meta:
        model = CardDesign
        fields = ["orientation", "photo_shape", "font_size", "header_color",
                  "show_school_contact_on_back", "footer_text", "authority_label"]
        labels = {"header_color": "Header colour (optional)",
                  "show_school_contact_on_back": "Print the school address and phone on the back",
                  "footer_text": "Text on the back", "authority_label": "Signature line title (optional)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["student_pick"] = services.chosen(self.instance.student_fields, services.STUDENT_FIELDS)
        self.initial["staff_pick"] = services.chosen(self.instance.staff_fields, services.STAFF_FIELDS)

    def _check(self, name):
        values = self.cleaned_data[name]
        if not values:
            raise forms.ValidationError("Choose at least one field.")
        if len(values) > services.MAX_FIELDS:
            raise forms.ValidationError(f"Choose at most {services.MAX_FIELDS} fields so the card stays readable.")
        return values

    def clean_student_pick(self):
        return self._check("student_pick")

    def clean_staff_pick(self):
        return self._check("staff_pick")

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.student_fields = ",".join(services.chosen(",".join(self.cleaned_data["student_pick"]), services.STUDENT_FIELDS))
        obj.staff_fields = ",".join(services.chosen(",".join(self.cleaned_data["staff_pick"]), services.STAFF_FIELDS))
        if commit:
            obj.save()
        return obj