from django.conf import settings
from django.db import models


class Customer(models.Model):
    """Source of truth for customer name/contact/address. A portal login (User) is optional (walk-in customers)."""
    STATUS = [("active", "Active"), ("inactive", "Inactive")]
    customer_id = models.CharField(max_length=20, unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="customer")
    name = models.CharField(max_length=150, db_index=True)
    mobile = models.CharField(max_length=15, unique=True)
    email = models.EmailField(unique=True, null=True, blank=True)
    alternate_contact = models.CharField(max_length=15, blank=True)
    address = models.TextField()
    city = models.CharField(max_length=80)
    state = models.CharField(max_length=80)
    pincode = models.CharField(max_length=10)
    registration_date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=STATUS, default="active")
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    @property
    def is_active(self):
        return self.status == "active"

    @property
    def full_address(self):
        return f"{self.address}, {self.city}, {self.state} - {self.pincode}"

    def __str__(self):
        return f"{self.customer_id} · {self.name}"
