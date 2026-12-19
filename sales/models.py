from django.conf import settings
from django.db import models
from django.db.models import Q

from billing.models import Invoice
from customers.models import Customer
from masters.models import Product


class Sale(models.Model):
    STATUS = [("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")]
    sale_number = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="sales")
    sale_date = models.DateField()
    status = models.CharField(max_length=10, choices=STATUS, default="draft", db_index=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    installation_charges = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    delivery_charges = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    charge_tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)   # frozen at save time
    tax_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    include_installation = models.BooleanField(default=False)
    installation_address = models.TextField(blank=True)
    payment_method = models.CharField(max_length=15, blank=True)   # method of the payment taken at confirmation
    remarks = models.TextField(blank=True)
    invoice = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(grand_total__gte=0), name="ck_sale_total")]

    @property
    def payment_status(self):
        return self.invoice.status if self.invoice_id else "—"

    def __str__(self):
        return self.sale_number


class SaleItem(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sale_items")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    serial_numbers = models.TextField(blank=True)  # comma separated; one per unit for complete RO units

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0, unit_price__gte=0, discount__gte=0), name="ck_saleitem_values"),
                       models.UniqueConstraint(fields=["sale", "product"], name="uq_saleitem_sale_product")]

    @property
    def serial_list(self):
        return [s for s in self.serial_numbers.split(",") if s]
