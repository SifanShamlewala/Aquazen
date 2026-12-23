from django.conf import settings
from django.db import models


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=200)
    message = models.TextField()
    notif_type = models.CharField(max_length=40, default="info")
    related_module = models.CharField(max_length=50, blank=True)
    related_id = models.PositiveIntegerField(null=True, blank=True)
    related_ref = models.CharField(max_length=100, blank=True)
    is_read = models.BooleanField(default=False)
    delivery_status = models.CharField(max_length=20, default="in_app")  # in_app / sent / failed
    dedupe_key = models.CharField(max_length=200, null=True, blank=True)  # recipient+record+stage uniqueness
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["user", "dedupe_key"], name="uq_notif_user_dedupe")]

    def __str__(self):
        return self.title


class EmailDeliveryLog(models.Model):
    STATUS = [("pending", "Pending"), ("sent", "Sent"), ("failed", "Failed"), ("gave_up", "Gave Up")]
    notification = models.ForeignKey(Notification, null=True, blank=True, on_delete=models.SET_NULL, related_name="email_logs")
    to_email = models.EmailField()
    subject = models.CharField(max_length=250)
    body = models.TextField(blank=True)          # '' for sensitive mails (OTP) - never stored
    is_retryable = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=STATUS, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=500, blank=True)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class EmailTemplate(models.Model):
    """Owner-editable email wording (PDF §32). Falls back to the built-in default when no row exists."""
    key = models.CharField(max_length=30, unique=True)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
