from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from customers.models import Customer

_FROZEN = ("service_job_id", "customer_id", "invoice_type", "invoice_date", "subtotal", "discount_total", "tax_total", "other_charges", "grand_total", "invoice_number")


class _NoDeleteQS(models.QuerySet):
    def delete(self):
        raise PermissionError("Invoices cannot be deleted. Use controlled cancellation / credit notes.")


class Invoice(models.Model):
    """Shared by sales and service billing. Financial content is frozen once issued (PDF §17.3)."""
    TYPES = [("sale", "Sales Invoice"), ("service", "Service Invoice")]
    STATUS = [("draft", "Draft"), ("issued", "Issued"), ("partially_paid", "Partially Paid"), ("paid", "Paid"), ("overdue", "Overdue"), ("cancelled", "Cancelled")]
    invoice_number = models.CharField(max_length=24, unique=True)
    invoice_type = models.CharField(max_length=10, choices=TYPES, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="invoices")
    invoice_date = models.DateField(default=timezone.localdate)
    due_date = models.DateField(null=True, blank=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    other_charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)   # installation / delivery / additional (before tax)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)     # successful payments only
    adjustment_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)  # credit notes / approved adjustments
    status = models.CharField(max_length=15, choices=STATUS, default="draft", db_index=True)
    notes = models.TextField(blank=True)
    service_job = models.ForeignKey("service.ServiceJob", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices")
    ro_unit = models.ForeignKey("machines.ROUnit", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = _NoDeleteQS.as_manager()

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(grand_total__gte=0, paid_amount__gte=0), name="ck_invoice_amounts"),
                       models.UniqueConstraint(fields=["service_job"], condition=Q(service_job__isnull=False) & ~Q(status="cancelled"), name="uq_one_live_invoice_per_job")]

    @property
    def outstanding(self):
        return max(self.grand_total - self.paid_amount - self.adjustment_amount, 0)

    @property
    def is_editable(self):
        return self.status == "draft"

    def save(self, *a, **kw):
        if not self._state.adding:
            old = Invoice.objects.filter(pk=self.pk).values(*_FROZEN, "status").first()
            if old and old["status"] != "draft":
                for f in _FROZEN:
                    if old[f] != getattr(self, f):
                        raise PermissionError("Issued invoices cannot be modified. Use a credit note or controlled cancellation.")
        super().save(*a, **kw)

    def delete(self, *a, **kw):
        raise PermissionError("Invoices cannot be deleted. Use controlled cancellation / credit notes.")

    def __str__(self):
        return self.invoice_number


class InvoiceItem(models.Model):
    ITEM_TYPES = [("product", "Product"), ("service", "Service"), ("spare_part", "Spare Part"), ("charge", "Charge")]
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="items")
    item_type = models.CharField(max_length=12, choices=ITEM_TYPES, default="product")
    description = models.CharField(max_length=250)
    product = models.ForeignKey("masters.Product", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    serial_number = models.CharField(max_length=300, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    def save(self, *a, **kw):
        if self.invoice.status != "draft":
            raise PermissionError("Items of an issued invoice cannot be changed.")
        super().save(*a, **kw)

    def delete(self, *a, **kw):
        raise PermissionError("Invoice items cannot be deleted.")


class Payment(models.Model):
    METHODS = [("cash", "Cash"), ("upi", "UPI (simulated)"), ("card", "Card (simulated)"), ("net_banking", "Net Banking (simulated)"), ("mock_gateway", "Mock Online Payment Gateway")]
    STATUS = [("success", "Success"), ("failed", "Failed"), ("pending", "Pending")]
    payment_number = models.CharField(max_length=24, unique=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="payments")
    payment_date = models.DateField(default=timezone.localdate)
    method = models.CharField(max_length=15, choices=METHODS)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=8, choices=STATUS, default="success", db_index=True)
    transaction_reference = models.CharField(max_length=60, blank=True)
    gateway_response = models.TextField(blank=True)
    remarks = models.CharField(max_length=300, blank=True)
    receipt_number = models.CharField(max_length=24, null=True, blank=True, unique=True)   # assigned when the payment succeeds
    request_token = models.CharField(max_length=64, null=True, blank=True, unique=True)  # duplicate-submit guard
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_payment_amount_pos")]


class PaymentTransaction(models.Model):
    """One row per gateway interaction (MockGateway attempt or later verification of a pending payment)."""
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="transactions")
    reference = models.CharField(max_length=40, unique=True)
    gateway = models.CharField(max_length=30, default="MockGateway")
    status = models.CharField(max_length=8, choices=Payment.STATUS)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    response = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class CreditNote(models.Model):
    credit_note_number = models.CharField(max_length=24, unique=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="credit_notes")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.CharField(max_length=300)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_creditnote_amount_pos")]
