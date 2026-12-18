from django import forms

from apps.academics.models import SchoolClass

from .models import Announcement

CHANNEL_FIELDS = (("send_inapp", "inapp"), ("send_email", "email"), ("send_sms", "sms"))


class ChannelMixin:
    def channels(self):
        return [channel for field, channel in CHANNEL_FIELDS if self.cleaned_data.get(field)]

    def check_channels(self, cleaned):
        if not any(cleaned.get(field) for field, _c in CHANNEL_FIELDS):
            self.add_error(None, "Choose at least one channel.")


class AnnouncementForm(ChannelMixin, forms.Form):
    title = forms.CharField(max_length=150)
    body = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 4}), label="Message")
    audience = forms.ChoiceField(choices=Announcement.Audience.choices)
    school_class = forms.ModelChoiceField(
        queryset=SchoolClass.objects.none(), required=False, label="Class (for 'one class')"
    )
    send_inapp = forms.BooleanField(required=False, label="In-app notification")
    send_email = forms.BooleanField(required=False, label="Email")
    send_sms = forms.BooleanField(required=False, label="SMS")

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["school_class"].queryset = SchoolClass.all_objects.filter(school=school)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("audience") == "parents_class" and not cleaned.get("school_class"):
            self.add_error("school_class", "Choose a class.")
        self.check_channels(cleaned)
        return cleaned


class ReminderForm(ChannelMixin, forms.Form):
    send_inapp = forms.BooleanField(required=False, label="In-app notification")
    send_email = forms.BooleanField(required=False, label="Email")
    send_sms = forms.BooleanField(required=False, label="SMS")

    def clean(self):
        cleaned = super().clean()
        self.check_channels(cleaned)
        return cleaned