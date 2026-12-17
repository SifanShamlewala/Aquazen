from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from masters.models import Product, Supplier


class _ImmutableQS(models.QuerySet):
    def update(self, **kw):
        raise PermissionError("Stock ledger rows are immutable.")

    def delete(self):
        raise PermissionError("Stock ledger rows cannot be deleted.")


class StockTransaction(models.Model):
    """Append-only stock ledger. Historical balances can never be overwritten; corrections are new rows (PDF §10.5)."""
    TYPES = [("opening", "Opening Stock"), ("purchase_inward", "Purchase Inward"), ("sale_outward", "Sales Outward"),
             ("installation_consumption", "Installation Consumption"), ("repair_consumption", "Repair Consumption"),
             ("filter_consumption", "Filter Replacement Consumption"), ("customer_return", "Customer Return"),
             ("supplier_return", "Supplier Return"), ("stock_adjustment", "Stock Adjustment"), ("damaged", "Damaged Stock"),
             ("stock_correction", "Stock Correction")]
    CONSUMPTION = ("installation_consumption", "repair_consumption", "filter_consumption")
    txn_number = models.CharField(max_length=24, unique=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_txns")
    txn_type = models.CharField(max_length=30, choices=TYPES, db_index=True)
    reference_type = models.CharField(max_length=30, blank=True)
    reference_number = models.CharField(max_length=40, blank=True, db_index=True)
    reference_id = models.PositiveIntegerField(null=True, blank=True)
    qty_in = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    qty_out = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    previous_balance = models.DecimalField(max_digits=12, decimal_places=2)
    new_balance = models.DecimalField(max_digits=12, decimal_places=2)
    txn_date = models.DateTimeField(default=timezone.now, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    remarks = models.CharField(max_length=300, blank=True)
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)  # blocks duplicate postings

    objects = _ImmutableQS.as_manager()

    class Meta:
        ordering = ["-txn_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=(Q(qty_in__gt=0, qty_out=0) | Q(qty_in=0, qty_out__gt=0)), name="ck_stock_one_direction"),
            models.CheckConstraint(condition=Q(new_balance__gte=0), name="ck_stock_balance_nonneg"),
        ]

    def save(self, *a, **kw):
        if not self._state.adding:
            raise PermissionError("Stock ledger rows are immutable.")
        super().save(*a, **kw)

    def delete(self, *a, **kw):
        raise PermissionError("Stock ledger rows cannot be deleted.")

    def __str__(self):
        return self.txn_number


class StockReservation(models.Model):
    """Reserved quantity (technician-submitted consumption awaiting approval) vs physically issued stock."""
    STATUS = [("reserved", "Reserved"), ("issued", "Issued"), ("released", "Released")]
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="reservations")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    reference_type = models.CharField(max_length=30)
    reference_id = models.PositiveIntegerField()
    reference_number = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="reserved", db_index=True)
    issue_txn = models.OneToOneField(StockTransaction, null=True, blank=True, on_delete=models.PROTECT, related_name="reservation")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="ck_reservation_qty_pos")]


class Purchase(models.Model):
    STATUS = [("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")]
    PAY = [("unpaid", "Unpaid"), ("partial", "Partially Paid"), ("paid", "Paid")]
    purchase_number = models.CharField(max_length=24, unique=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchases")
    purchase_date = models.DateField()
    supplier_invoice_number = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="draft", db_index=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    returned_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payment_status = models.CharField(max_length=10, choices=PAY, default="unpaid", db_index=True)
    stock_posted = models.BooleanField(default=False)  # guard against duplicate stock inward
    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(grand_total__gte=0, paid_amount__gte=0), name="ck_purchase_amounts")]

    @property
    def balance(self):
        return self.grand_total - self.paid_amount - self.returned_amount

    def __str__(self):
        return self.purchase_number


class PurchaseItem(models.Model):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="purchase_items")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)   # absolute amount for the line
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0, unit_price__gte=0, discount__gte=0), name="ck_pitem_values"),
                       models.UniqueConstraint(fields=["purchase", "product"], name="uq_pitem_purchase_product")]


class PurchaseReturn(models.Model):
    return_number = models.CharField(max_length=24, unique=True)
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="returns")
    return_date = models.DateField()
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    remarks = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class PurchaseReturnItem(models.Model):
    purchase_return = models.ForeignKey(PurchaseReturn, on_delete=models.CASCADE, related_name="items")
    purchase_item = models.ForeignKey(PurchaseItem, on_delete=models.PROTECT, related_name="return_items")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    stock_txn = models.OneToOneField(StockTransaction, on_delete=models.PROTECT, related_name="purchase_return_item")


class SupplierPayment(models.Model):
    METHODS = [("cash", "Cash"), ("upi", "UPI"), ("bank_transfer", "Bank Transfer"), ("cheque", "Cheque"), ("card", "Card")]
    payment_number = models.CharField(max_length=24, unique=True)
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="payments")
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    method = models.CharField(max_length=15, choices=METHODS)
    reference = models.CharField(max_length=80, blank=True)
    remarks = models.CharField(max_length=300, blank=True)
    request_token = models.CharField(max_length=64, null=True, blank=True, unique=True)  # duplicate-submit guard
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_spay_amount_pos")]


class StockAdjustment(models.Model):
    TYPES = [("adjustment", "Stock Adjustment"), ("correction", "Stock Correction"), ("damaged", "Damaged Stock"), ("customer_return", "Customer Return")]
    adjustment_number = models.CharField(max_length=24, unique=True)
    adj_type = models.CharField(max_length=20, choices=TYPES, db_index=True)
    adj_date = models.DateField()
    reason = models.CharField(max_length=300)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class StockAdjustmentItem(models.Model):
    adjustment = models.ForeignKey(StockAdjustment, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="adjustment_items")
    direction = models.CharField(max_length=3, choices=[("in", "Increase"), ("out", "Decrease")])
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    stock_txn = models.OneToOneField(StockTransaction, on_delete=models.PROTECT, related_name="adjustment_item")
