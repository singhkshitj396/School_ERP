import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.text import slugify

from .backends import normalize_phone
from .models import Role

User = get_user_model()


class PasswordLoginForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Username, phone or email"
        self.fields["username"].max_length = 254
        self.fields["username"].widget.attrs["maxlength"] = 254


class OTPRequestForm(forms.Form):
    identifier = forms.CharField(max_length=254, label="Phone number or email")

    def clean_identifier(self):
        value = self.cleaned_data["identifier"].strip()
        if "@" in value:
            try:
                validate_email(value)
            except ValidationError:
                raise forms.ValidationError("Enter a valid email address.")
        elif not re.fullmatch(r"\+?\d{10,15}", normalize_phone(value)):
            raise forms.ValidationError("Enter a valid phone number or email address.")
        return value


class OTPVerifyForm(forms.Form):
    code = forms.CharField(max_length=10, label="Code")

    def clean_code(self):
        value = self.cleaned_data["code"].strip()
        if not value.isdigit():
            raise forms.ValidationError("The code contains digits only.")
        return value


class RoleForm(forms.Form):
    name = forms.CharField(max_length=100)

    def __init__(self, *args, school, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.code = ""

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        code = slugify(name)
        if not code:
            raise forms.ValidationError("Enter a name with letters or digits.")
        if Role.all_objects.filter(school=self.school, code=code).exists():
            raise forms.ValidationError("A role with this name already exists.")
        self.code = code
        return name


class UserForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput, required=False, strip=False,
        help_text="Required for new users. Leave blank on edit to keep the current password.",
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "role", "is_active"]

    def __init__(self, *args, school, editing_self=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.school = school
        self.fields["role"].queryset = Role.all_objects.filter(school=school)
        self.fields["role"].required = True
        if editing_self:  # an admin cannot demote or deactivate themselves
            del self.fields["role"]
            del self.fields["is_active"]
        if self.instance.pk is None:
            self.fields["password"].required = True

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip()
        if email:
            clash = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk)
            if clash.exists():
                raise forms.ValidationError("This email is already used by another user.")
        return email

    def clean_password(self):
        pw = self.cleaned_data.get("password", "")
        if pw:
            validate_password(pw, self.instance)
        return pw

    def save(self, commit=True):
        user = super().save(commit=False)
        user.school = self.school
        pw = self.cleaned_data.get("password")
        if pw:
            user.set_password(pw)
        if commit:
            user.save()
        return user