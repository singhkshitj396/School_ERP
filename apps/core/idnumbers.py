import re

from django import forms


def clean_aadhaar_value(raw):
    value = re.sub(r"[\s\-]", "", raw or "")
    if value and not re.fullmatch(r"[2-9]\d{11}", value):
        raise forms.ValidationError("Aadhaar must be 12 digits.")
    return value


def clean_pan_value(raw):
    value = (raw or "").strip().upper()
    if value and not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", value):
        raise forms.ValidationError("Enter a valid PAN (for example ABCDE1234F).")
    return value