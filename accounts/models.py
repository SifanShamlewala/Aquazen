from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Role(models.Model):
    OWNER, TECHNICIAN, CUSTOMER = "owner", "technician", "customer"
    NAMES = {OWNER: "Business Owner / Administrator", TECHNICIAN: "Technician", CUSTOMER: "Customer"}
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=60)

    @classmethod
    def for_code(cls, code):
        obj, _ = cls.objects.get_or_create(code=code, defaults={"name": cls.NAMES[code]})
        return obj

    def __str__(self):
        return self.name


class User(AbstractUser):
    """Login identity. One Role -> many Users. Used only for auth/sessions (no Django admin)."""
    email = models.EmailField(unique=True)
    mobile = models.CharField(max_length=15, unique=True, null=True, blank=True)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="users")
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    REQUIRED_FIELDS = ["email"]

    def save(self, *a, **kw):
        self.email = (self.email or "").strip().lower()
        if not self.mobile:
            self.mobile = None
        super().save(*a, **kw)

    @property
    def role_code(self):
        return self.role.code if self.role_id else None

    @property
    def display_name(self):
        p = getattr(self, "profile", None)
        return (p.full_name if p and p.full_name else self.username)

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

    def register_failed_login(self):
        self.failed_login_count += 1
        if self.failed_login_count >= settings.MAX_FAILED_LOGINS:
            self.locked_until = timezone.now() + timedelta(minutes=settings.LOCKOUT_MINUTES)
            self.failed_login_count = 0
        self.save(update_fields=["failed_login_count", "locked_until"])

    def clear_failed_logins(self):
        if self.failed_login_count or self.locked_until:
            self.failed_login_count, self.locked_until = 0, None
            self.save(update_fields=["failed_login_count", "locked_until"])


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    full_name = models.CharField(max_length=150)
    employee_code = models.CharField(max_length=20, unique=True, null=True, blank=True)  # TEC-YYYY-NNNN for technicians
    address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    pincode = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.full_name


class PasswordResetOTP(models.Model):
    """Only a salted hash of the OTP is stored."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="reset_otps")
    otp_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    is_used = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"])]
