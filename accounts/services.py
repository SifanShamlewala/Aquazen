import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from core.numbering import next_number
from notifications.email_templates import render_email
from notifications.services import notify, notify_owners, send_email

from .models import PasswordResetOTP, Role, User, UserProfile


@transaction.atomic
def create_user(*, username, email, password, role_code, full_name, mobile=None, address="", city="", state="", pincode=""):
    user = User(username=username, email=email, mobile=mobile or None, role=Role.for_code(role_code))
    user.set_password(password)
    user.save()
    code = next_number("technician") if role_code == Role.TECHNICIAN else None
    UserProfile.objects.create(user=user, full_name=full_name, employee_code=code, address=address, city=city, state=state, pincode=pincode)
    return user


def send_registration_notifications(user):
    name = user.display_name
    notify(user, "Welcome to Aquazen", "Your customer account has been created. You can now sign in to view your RO machines, book services and track your bills.", notif_type="registration",
           module="accounts", record_id=user.pk, record_ref=user.username)
    notify_owners("New customer registration", f"{name} ({user.email}) has registered.", notif_type="registration",
                  module="accounts", record_id=user.pk, record_ref=user.username, email=False)


# ---------- OTP ----------
def issue_otp(user):
    """Returns (ok, reason). Enforces hourly cap and resend cooldown; invalidates older OTPs."""
    now = timezone.now()
    recent = PasswordResetOTP.objects.filter(user=user, created_at__gte=now - timedelta(hours=1))
    if recent.count() >= settings.OTP_MAX_PER_HOUR:
        return False, "limit"
    last = recent.first()
    if last and (now - last.created_at).total_seconds() < settings.OTP_RESEND_COOLDOWN_SECONDS:
        return False, "cooldown"
    PasswordResetOTP.objects.filter(user=user, is_used=False).update(is_used=True)
    otp = f"{secrets.randbelow(10**6):06d}"
    PasswordResetOTP.objects.create(user=user, otp_hash=make_password(otp), expires_at=now + timedelta(minutes=settings.OTP_VALID_MINUTES))
    subject, body = render_email("otp", name=user.display_name, otp=otp, minutes=settings.OTP_VALID_MINUTES)
    send_email(user.email, subject, body, sensitive=True)
    return True, "sent"


def verify_otp(user, otp):
    """Returns (ok, message)."""
    rec = PasswordResetOTP.objects.filter(user=user, is_used=False).first()
    if not rec:
        return False, "No active OTP. Please request a new one."
    if rec.expires_at < timezone.now():
        rec.is_used = True
        rec.save(update_fields=["is_used"])
        return False, "OTP has expired. Please request a new one."
    if rec.attempts >= settings.OTP_MAX_ATTEMPTS:
        rec.is_used = True
        rec.save(update_fields=["is_used"])
        return False, "Too many incorrect attempts. Please request a new OTP."
    if not check_password(otp or "", rec.otp_hash):
        rec.attempts += 1
        if rec.attempts >= settings.OTP_MAX_ATTEMPTS:
            rec.is_used = True
        rec.save(update_fields=["attempts", "is_used"])
        if rec.is_used:
            return False, "Too many incorrect attempts. Please request a new OTP."
        return False, "Incorrect OTP."
    rec.is_used = True
    rec.save(update_fields=["is_used"])
    return True, ""
