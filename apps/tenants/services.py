# apps/authentication/services.py
import math, logging
from django.conf import settings
from django.core.mail import send_mail
from .models import ActivityLog

class TwoFactorAuthService:
    @staticmethod
    def send_otp(user, method=None):
        method = method or user.two_factor_method or 'OTP_EMAIL'
        code = user.generate_otp()
        target_info = user.email if method == 'OTP_EMAIL' else user.phone_number

        if method == 'OTP_EMAIL' and user.email:
            send_mail(
                subject="Your Verification Code - Royal Public School ERP",
                message=f"Your one-time login PIN is: {code} (Valid for 5 minutes).",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                fail_silently=True
            )
        
        ActivityLog.objects.create(user=user, action=f"Dispatched 2FA OTP via {method}", module="AUTH_2FA")
        return {'success': True, 'code': code if settings.DEBUG else None, 'message': f"OTP sent to {target_info}."}

    @staticmethod
    def verify_face_embedding(user, incoming_embedding, threshold=0.82):
        stored = user.face_embedding
        if not stored or not incoming_embedding: return False, 0.0
        try:
            dot_product = sum(a * b for a, b in zip(stored, incoming_embedding))
            norm_a = math.sqrt(sum(a * a for a in stored))
            norm_b = math.sqrt(sum(b * b for b in incoming_embedding))
            if norm_a == 0 or norm_b == 0: return False, 0.0
            similarity = dot_product / (norm_a * norm_b)
            return (similarity >= threshold), round(similarity * 100, 2)
        except Exception:
            return False, 0.0