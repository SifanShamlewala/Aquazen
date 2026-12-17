from django.db import models, transaction
from django.db.models import F

from .crypto import decrypt, encrypt


class NumberSequence(models.Model):
    """Concurrency-safe counters. Numbers are never derived from COUNT() and never reused."""
    key = models.CharField(max_length=40)
    year = models.PositiveIntegerField(default=0)  # 0 = non-yearly sequence
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["key", "year"], name="uq_numseq_key_year")]

    def __str__(self):
        return f"{self.key}/{self.year}: {self.last_value}"


class BusinessProfile(models.Model):
    """Singleton (pk=1): business info + application configuration (PDF section 32)."""
    business_name = models.CharField(max_length=150, default="Aquazen")
    tagline = models.CharField(max_length=200, blank=True, default="RO Water Purifier Sales & Service")
    logo = models.FileField(upload_to="logos/", blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    pincode = models.CharField(max_length=10, blank=True)
    contact_number = models.CharField(max_length=20, blank=True)
    business_email = models.EmailField(blank=True)
    gstin = models.CharField(max_length=20, blank=True)
    working_hours = models.CharField(max_length=200, blank=True, default="Mon-Sat, 9:00 AM - 6:00 PM")
    map_embed_url = models.URLField(blank=True)
    service_coverage = models.TextField(blank=True)

    currency = models.CharField(max_length=5, default="INR")
    currency_symbol = models.CharField(max_length=3, default="₹")
    date_format = models.CharField(max_length=20, default="d-m-Y")
    invoice_prefix = models.CharField(max_length=10, default="INV")
    default_tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=18)

    # Email / SMTP (password stored encrypted)
    email_enabled = models.BooleanField(default=True)
    smtp_host = models.CharField(max_length=150, blank=True)
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username = models.CharField(max_length=150, blank=True)
    smtp_password_enc = models.TextField(blank=True)
    smtp_use_tls = models.BooleanField(default=True)
    from_email = models.EmailField(blank=True)

    maintenance_reminder_days = models.CharField(max_length=60, default="30,15,7,0")
    warranty_reminder_days = models.CharField(max_length=60, default="30,15,7,0")
    upload_max_mb = models.PositiveIntegerField(default=5)

    def set_smtp_password(self, raw):
        self.smtp_password_enc = encrypt(raw)

    @property
    def smtp_password(self):
        return decrypt(self.smtp_password_enc)

    @staticmethod
    def parse_days(value):
        out = []
        for part in (value or "").split(","):
            part = part.strip()
            if part.isdigit():
                out.append(int(part))
        return sorted(set(out), reverse=True)

    @property
    def maintenance_days(self):
        return self.parse_days(self.maintenance_reminder_days)

    @property
    def warranty_days(self):
        return self.parse_days(self.warranty_reminder_days)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return self.business_name


class ContactEnquiry(models.Model):
    name = models.CharField(max_length=120)
    email = models.EmailField()
    mobile = models.CharField(max_length=15, blank=True)
    subject = models.CharField(max_length=150)
    message = models.TextField()
    is_handled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
