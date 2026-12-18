import hmac
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from integrations import sms as sms_integration
from integrations.base import NotConfigured

from .models import OneTimeCode


class OTPError(Exception):
    pass


class OTPRateLimited(OTPError):
    pass


class OTPDeliveryError(OTPError):
    pass


def _hash(code, salt):
    digest = hmac.new(
        settings.SECRET_KEY.encode(), (salt + code).encode(), hashlib.sha256
    ).hexdigest()
    return f"{salt}${digest}"


def _matches(code, stored):
    salt = stored.partition("$")[0]
    return hmac.compare_digest(_hash(code, salt), stored)


def channel_for(identifier):
    return OneTimeCode.CHANNEL_EMAIL if "@" in identifier else OneTimeCode.CHANNEL_SMS


def check_channel_ready(channel):
    """Raises NotConfigured if the channel cannot deliver."""
    if channel == OneTimeCode.CHANNEL_SMS:
        sms_integration.get_gateway()


@transaction.atomic
def issue_otp(user, channel):
    now = timezone.now()
    codes = OneTimeCode.objects.filter(user=user)

    last = codes.order_by("-created_at").first()
    if last and (now - last.created_at).total_seconds() < settings.OTP_RESEND_COOLDOWN_SECONDS:
        raise OTPRateLimited("Please wait before requesting another code.")
    if codes.filter(created_at__gte=now - timedelta(hours=1)).count() >= settings.OTP_MAX_PER_HOUR:
        raise OTPRateLimited("Too many codes requested. Try again later.")

    gateway = None
    if channel == OneTimeCode.CHANNEL_SMS:
        gateway = sms_integration.get_gateway()  # may raise NotConfigured

    code = "".join(secrets.choice("0123456789") for _ in range(settings.OTP_LENGTH))
    codes.filter(consumed_at__isnull=True).update(consumed_at=now)  # invalidate older codes
    otp = OneTimeCode.objects.create(
        user=user,
        channel=channel,
        code_hash=_hash(code, secrets.token_hex(8)),
        expires_at=now + timedelta(minutes=settings.OTP_EXPIRY_MINUTES),
    )

    text = f"{code} is your login code. It expires in {settings.OTP_EXPIRY_MINUTES} minutes."
    try:
        if channel == OneTimeCode.CHANNEL_SMS:
            gateway.send(user.phone, text)
        else:
            send_mail("Your login code", text, None, [user.email], fail_silently=False)
    except NotConfigured:
        raise
    except Exception as exc:
        raise OTPDeliveryError("Could not deliver the code.") from exc
    return otp


@transaction.atomic
def verify_otp(user, code):
    now = timezone.now()
    otp = (
        OneTimeCode.objects.select_for_update()
        .filter(user=user, consumed_at__isnull=True, expires_at__gt=now)
        .order_by("-created_at")
        .first()
    )
    if otp is None:
        return False
    if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
        otp.consumed_at = now
        otp.save(update_fields=["consumed_at", "updated_at"])
        return False

    otp.attempts += 1
    if _matches(code, otp.code_hash):
        otp.consumed_at = now
        otp.save(update_fields=["attempts", "consumed_at", "updated_at"])
        return True
    if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
        otp.consumed_at = now
    otp.save(update_fields=["attempts", "consumed_at", "updated_at"])
    return False