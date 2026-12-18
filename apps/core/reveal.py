from cryptography.fernet import InvalidToken
from django.shortcuts import render

from . import fieldcrypto

ID_FIELDS = {
    "aadhaar": ("Aadhaar number", "aadhaar_enc"),
    "pan": ("PAN", "pan_enc"),
    "account": ("Bank account number", "bank_account_enc"),
}


def password_ok(request):
    """Re-checks the logged-in user's own password. Wrong attempts count towards lockout."""
    user = request.user
    password = request.POST.get("password", "")
    if user.is_locked() or not password:
        return False
    if user.check_password(password):
        user.reset_failed_logins()
        return True
    user.register_failed_login(request=request)
    return False


def reveal_value(request, enc_value):
    """Returns (value, error). Exactly one of them is empty."""
    if not enc_value:
        return None, "No number is stored."
    if not password_ok(request):
        return None, "Wrong password, or the account is locked."
    try:
        return fieldcrypto.decrypt_text(enc_value), ""
    except (InvalidToken, ValueError):
        return None, "The stored number could not be decrypted (the encryption key may have changed)."


def format_number(which, value):
    if which == "aadhaar" and len(value) == 12:
        return " ".join(value[i:i + 4] for i in range(0, 12, 4))
    return value


def reveal_page(request, *, label, owner, value, which, back_url):
    response = render(request, "reveal.html", {
        "label": label, "owner": owner, "value": format_number(which, value),
        "back_url": back_url,
    })
    response["Cache-Control"] = "private, no-store"
    return response