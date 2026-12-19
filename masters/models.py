from django.db import models
from django.db.models import Q


class ROBrand(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    logo = models.FileField(upload_to="brands/", blank=True)
    contact_info = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


RO_TYPES = [("domestic_ro", "Domestic RO"), ("commercial_ro", "Commercial RO"), ("ro_uv", "RO + UV"),
            ("ro_uf", "RO + UF"), ("ro_uv_uf", "RO + UV + UF")]


class ROModel(models.Model):
    brand = models.ForeignKey(ROBrand, on_delete=models.PROTECT, related_name="models")
    name = models.CharField(max_length=120)
    model_number = models.CharField(max_length=60, unique=True)
    ro_type = models.CharField(max_length=20, choices=RO_TYPES)
    purification_technology = models.CharField(max_length=150, blank=True)
    tank_capacity = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True)  # litres
    description = models.TextField(blank=True)
    warranty_months = models.PositiveIntegerField(default=12)
    filter_interval_days = models.PositiveIntegerField(default=180)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(warranty_months__lte=120), name="ck_romodel_warranty")]

    def __str__(self):
        return f"{self.brand.name} {self.name} ({self.model_number})"


class ProductCategory(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "product categories"

    def __str__(self):
        return self.name


class Unit(models.Model):
    name = models.CharField(max_length=40, unique=True)
    description = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Supplier(models.Model):
    name = models.CharField(max_length=150, unique=True)
    contact_person = models.CharField(max_length=100, blank=True)
    mobile = models.CharField(max_length=15, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    gstin = models.CharField(max_length=20, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


PRODUCT_TYPES = [("complete_unit", "Complete RO Unit"), ("spare_part", "Spare Part"), ("filter", "Filter"),
                 ("consumable", "Consumable"), ("accessory", "Accessory")]


class Product(models.Model):
    """Product master for complete RO units and components. current_stock is changed ONLY by inventory services (Day 3 ledger)."""
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=30, unique=True)
    category = models.ForeignKey(ProductCategory, on_delete=models.PROTECT, related_name="products")
    brand = models.ForeignKey(ROBrand, null=True, blank=True, on_delete=models.PROTECT, related_name="products")
    ro_model = models.ForeignKey("masters.ROModel", null=True, blank=True, on_delete=models.PROTECT, related_name="products")  # required for complete RO units
    product_type = models.CharField(max_length=20, choices=PRODUCT_TYPES)
    description = models.TextField(blank=True)
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="products")
    purchase_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=18)
    opening_stock = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    min_stock_level = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reorder_level = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    current_stock = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.PROTECT, related_name="products")
    image = models.FileField(upload_to="products/", blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["name"]), models.Index(fields=["product_type"])]
        constraints = [
            models.CheckConstraint(condition=Q(purchase_price__gte=0, selling_price__gte=0), name="ck_product_prices"),
            models.CheckConstraint(condition=Q(tax_rate__gte=0, tax_rate__lte=100), name="ck_product_tax"),
            models.CheckConstraint(condition=Q(current_stock__gte=0), name="ck_product_stock_nonneg"),
        ]

    @property
    def stock_status(self):
        if self.current_stock <= 0:
            return "Out of Stock"
        if self.current_stock <= self.min_stock_level:
            return "Low Stock"
        return "In Stock"

    def __str__(self):
        return f"{self.code} · {self.name}"


class ServiceMaster(models.Model):
    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=30, unique=True)
    description = models.TextField(blank=True)
    standard_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    estimated_duration_minutes = models.PositiveIntegerField(default=60)
    applicable_ro_types = models.CharField(max_length=200, blank=True)  # CSV of RO_TYPES keys; blank = all
    default_maintenance_interval_days = models.PositiveIntegerField(null=True, blank=True)
    show_on_website = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(standard_charge__gte=0), name="ck_service_charge")]

    @property
    def applicable_labels(self):
        keys = [k for k in self.applicable_ro_types.split(",") if k]
        d = dict(RO_TYPES)
        return ", ".join(d.get(k, k) for k in keys) or "All RO types"

    def __str__(self):
        return self.name
