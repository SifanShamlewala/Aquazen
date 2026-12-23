"""Central notification + email engine (PDF section 20)."""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from core.models import BusinessProfile

from .email_templates import TYPE_TO_KEY, render_email
from .models import EmailDeliveryLog, Notification

log = logging.getLogger(__name__)
MAX_EMAIL_ATTEMPTS = 5


def _connection(biz):
    if biz.smtp_host:
        return get_connection(backend="django.core.mail.backends.smtp.EmailBackend", host=biz.smtp_host, port=biz.smtp_port,
                              username=biz.smtp_username or None, password=biz.smtp_password or None,
                              use_tls=biz.smtp_use_tls, timeout=10, fail_silently=False)
    return get_connection()


def _deliver(entry, body):
    """One delivery attempt; updates the log row. Never raises."""
    biz = BusinessProfile.get()
    entry.attempts += 1
    try:
        sender = f"{biz.business_name} <{biz.from_email}>" if biz.from_email else settings.DEFAULT_FROM_EMAIL
        EmailMessage(entry.subject, body, sender, [entry.to_email], connection=_connection(biz)).send()
        entry.status, entry.sent_at, entry.last_error, entry.next_retry_at = "sent", timezone.now(), "", None
    except Exception as exc:  # noqa: BLE001 - delivery must never break business transactions
        entry.last_error = f"{type(exc).__name__}: {exc}"[:500]
        if not entry.is_retryable or entry.attempts >= MAX_EMAIL_ATTEMPTS:
            entry.status, entry.next_retry_at = "gave_up", None
        else:
            entry.status = "failed"
            entry.next_retry_at = timezone.now() + timedelta(minutes=5 * 2 ** (entry.attempts - 1))
    entry.save()
    return entry


def send_email(to_email, subject, body, *, notification=None, sensitive=False):
    """Send + log. sensitive=True (OTP) -> body is not stored and the mail is not retried."""
    biz = BusinessProfile.get()
    entry = EmailDeliveryLog.objects.create(
        to_email=to_email, subject=subject, notification=notification,
        body="" if sensitive else body, is_retryable=not sensitive)
    if not biz.email_enabled:
        entry.status, entry.last_error = "gave_up", "Email disabled in Business Settings"
        entry.save()
        return entry
    return _deliver(entry, body)


def retry_failed_emails():
    """Called by `manage.py retry_failed_emails` (cron / Task Scheduler)."""
    due = EmailDeliveryLog.objects.filter(status="failed", is_retryable=True, next_retry_at__lte=timezone.now())
    n_ok = 0
    for entry in due:
        if _deliver(entry, entry.body).status == "sent":
            n_ok += 1
            if entry.notification_id:
                Notification.objects.filter(pk=entry.notification_id).update(delivery_status="sent")
    return due.count(), n_ok


def notify(user, title, message, *, notif_type="info", module="", record_id=None, record_ref="",
           dedupe_key=None, email=True, email_subject=None):
    """Create an in-app notification (+ email). Returns None if a duplicate (same user+dedupe_key)."""
    try:
        with transaction.atomic():
            n = Notification.objects.create(
                user=user, title=title, message=message, notif_type=notif_type, related_module=module,
                related_id=record_id, related_ref=record_ref, dedupe_key=dedupe_key)
    except IntegrityError:
        return None
    if email and user.email:
        subject, body = render_email(TYPE_TO_KEY.get(notif_type, "general"), name=user.display_name, title=title, message=message)
        entry = send_email(user.email, email_subject or subject, body, notification=n)
        n.delivery_status = "sent" if entry.status == "sent" else "failed"
        n.save(update_fields=["delivery_status"])
    return n


def notify_owners(title, message, **kw):
    from accounts.models import User
    key = kw.pop("dedupe_key", None)
    out = []
    for owner in User.objects.filter(role__code="owner", is_active=True):
        out.append(notify(owner, title, message, dedupe_key=f"{key}:{owner.pk}" if key else None, **kw))
    return out


def render_message(template, **ctx):
    return render_to_string(f"emails/{template}", {"business": BusinessProfile.get(), **ctx})


def retry_entry_now(entry_id):
    """Owner-triggered retry of one failed email (ignores the back-off timer)."""
    entry = EmailDeliveryLog.objects.get(pk=entry_id)
    if entry.status not in ("failed", "gave_up") or not entry.is_retryable or not entry.body:
        return entry
    entry.status = "failed"
    entry.save(update_fields=["status"])
    entry = _deliver(entry, entry.body)
    if entry.status == "sent" and entry.notification_id:
        Notification.objects.filter(pk=entry.notification_id).update(delivery_status="sent")
    return entry
