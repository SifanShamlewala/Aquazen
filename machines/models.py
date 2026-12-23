from datetime import date, timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from billing.models import Invoice
from customers.models import Customer
from masters.models import Product, ROModel


class ROUnit(models.Model):
    """One physical purifier owned by a customer (PDF §9). Never deleted; deactivation keeps history."""
    STATUS = [("pending_installation", "Pending Installation"), ("active", "Active"), ("under_maintenance", "Under Maintenance"),
              ("temporarily_inactive", "Temporarily Inactive"), ("deactivated", "Deactivated")]
    VERIFY = [("verified", "Verified"), ("pending", "Pending Verification"), ("rejected", "Rejected")]
    SOURCES = [("sale", "Product sale"), ("manual", "Admin registration"), ("customer", "Customer request")]
    unit_id = models.CharField(max_length=20, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="ro_units")
    ro_model = models.ForeignKey(ROModel, on_delete=models.PROTECT, related_name="units")
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    serial_number = models.CharField(max_length=60, unique=True)
    purchase_date = models.DateField(null=True, blank=True)
    purchase_invoice = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="ro_units")
    purchase_invoice_ref = models.CharField(max_length=60, blank=True)
    installation_date = models.DateField(null=True, blank=True)
    installation_address = models.TextField()
    installation_technician = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=22, choices=STATUS, default="pending_installation", db_index=True)
    verification_status = models.CharField(max_length=10, choices=VERIFY, default="verified", db_index=True)
    source = models.CharField(max_length=10, choices=SOURCES, default="manual")
    machine_notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @property
    def brand(self):
        return self.ro_model.brand

    @property
    def product_warranty(self):
        return self.warranties.filter(warranty_type="product").order_by("-id").first()

    @property
    def last_service_date(self):
        j = self.service_jobs.filter(status="completed").order_by("-completed_at").first()
        return timezone.localtime(j.completed_at).date() if j and j.completed_at else None

    def __str__(self):
        return f"{self.unit_id} ({self.serial_number})"


class Warranty(models.Model):
    """Product / component warranty. start_date is null until the warranty starts (e.g. installation pending)."""
    TYPES = [("product", "Product Warranty"), ("component", "Component Warranty")]
    warranty_number = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="warranties")
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="warranties")
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    serial_number = models.CharField(max_length=60, blank=True)
    warranty_type = models.CharField(max_length=10, choices=TYPES, default="product")
    duration_months = models.PositiveIntegerField(default=12)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    terms = models.TextField(blank=True)
    is_voided = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @property
    def status(self):
        if self.is_voided:
            return "voided"
        if not self.start_date or not self.end_date:
            return "not_started"
        today = timezone.localdate()
        if self.end_date < today:
            return "expired"
        from core.models import BusinessProfile
        days = BusinessProfile.get().warranty_days
        soon = max(days) if days else 30
        return "expiring_soon" if (self.end_date - today).days <= soon else "active"

    @property
    def days_left(self):
        return (self.end_date - timezone.localdate()).days if self.end_date else None

    @property
    def status_label(self):
        return self.status.replace("_", " ").title()


class UnitHistory(models.Model):
    """Status changes and ownership transfers – retained forever (PDF §9.3)."""
    EVENTS = [("registered", "Registered"), ("status_change", "Status change"), ("transfer", "Ownership transfer"), ("installed", "Installed"), ("verification", "Verification")]
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.CASCADE, related_name="history")
    event = models.CharField(max_length=15, choices=EVENTS)
    from_value = models.CharField(max_length=100, blank=True)
    to_value = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=300, blank=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
