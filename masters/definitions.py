import re
from decimal import Decimal

from core.crud import F, Master
from core.numbering import next_number

from .models import PRODUCT_TYPES, RO_TYPES, Product, ProductCategory, ROBrand, ROModel, ServiceMaster, Supplier, Unit

active = lambda model: (lambda: model.objects.filter(is_active=True).order_by("name"))
fmt = lambda x: f"₹{x:,.2f}"


class BrandMaster(Master):
    key, slug, model, title, plural, icon = "brand", "brands", ROBrand, "RO Brand", "RO Brands", "tags"
    fields = [F("name", "Brand name", required=True, unique=True), F("contact_info", "Contact information", maxlen=200),
              F("description", "Description", "textarea", col="col-12"), F("logo", "Logo (optional)", "image", col="col-12")]
    columns = [("Brand", "name", "name"), ("Contact", None, "contact_info"), ("Models", None, lambda o: o.models.count()),
               ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge"), ("Created", "created", lambda o: o.created_at.strftime("%d-%m-%Y"))]
    search_fields, sort_map, default_sort = ("name", "description", "contact_info"), {"name": "name", "status": "is_active", "created": "created_at"}, "name"
    detail = [("Brand name", "name"), ("Description", "description"), ("Contact information", "contact_info"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge"),
              ("Created", lambda o: o.created_at.strftime("%d-%m-%Y %H:%M"))]

    def related(self, o):
        return [{"title": "Models", "headers": ["Model", "Number", "Type"], "rows": [[m.name, m.model_number, m.get_ro_type_display()] for m in o.models.all()]}]


class ModelMaster(Master):
    key, slug, model, title, plural, icon = "model", "models", ROModel, "RO Model", "RO Models", "diagram-3"
    select_related = ("brand",)
    fields = [F("brand", "Brand", "fk", required=True, queryset=active(ROBrand)), F("name", "Model name", required=True),
              F("model_number", "Model number", required=True, unique=True, upper=True), F("ro_type", "RO type", "select", required=True, choices=RO_TYPES),
              F("purification_technology", "Purification technology"), F("tank_capacity", "Tank capacity (litres)", "decimal", min=0, max=9999),
              F("warranty_months", "Standard warranty (months)", "int", required=True, min=0, max=120, default=12),
              F("filter_interval_days", "Default filter replacement interval (days)", "int", required=True, min=1, max=3650, default=180),
              F("description", "Product description", "textarea", col="col-12")]
    columns = [("Model", "name", "name"), ("Brand", "brand", "brand.name"), ("Number", "number", "model_number"), ("Type", "type", lambda o: o.get_ro_type_display()),
               ("Warranty", None, lambda o: f"{o.warranty_months} mo"), ("Filter interval", None, lambda o: f"{o.filter_interval_days} d"),
               ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields = ("name", "model_number", "brand__name", "purification_technology")
    sort_map = {"name": "name", "brand": "brand__name", "number": "model_number", "type": "ro_type", "status": "is_active"}
    default_sort = "brand__name"
    detail = [("Brand", "brand.name"), ("Model name", "name"), ("Model number", "model_number"), ("RO type", lambda o: o.get_ro_type_display()),
              ("Purification technology", "purification_technology"), ("Tank capacity", lambda o: f"{o.tank_capacity} L" if o.tank_capacity else None),
              ("Standard warranty", lambda o: f"{o.warranty_months} months"), ("Default filter interval", lambda o: f"{o.filter_interval_days} days"),
              ("Description", "description"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]

    def filter_defs(self):
        return [{"name": "brand", "label": "Brand", "field": "brand_id", "choices": [(b.pk, b.name) for b in ROBrand.objects.order_by("name")]},
                {"name": "type", "label": "Type", "field": "ro_type", "choices": RO_TYPES}]


class CategoryMaster(Master):
    key, slug, model, title, plural, icon = "category", "categories", ProductCategory, "Product Category", "Product Categories", "collection"
    fields = [F("name", "Category name", required=True, unique=True), F("description", "Description", "textarea", col="col-12")]
    columns = [("Category", "name", "name"), ("Products", None, lambda o: o.products.count()), ("Description", None, "description"),
               ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields, sort_map, default_sort = ("name", "description"), {"name": "name", "status": "is_active"}, "name"
    detail = [("Category", "name"), ("Description", "description"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]

    def related(self, o):
        return [{"title": "Products", "headers": ["Code", "Product", "Stock"], "rows": [[p.code, p.name, p.current_stock] for p in o.products.all()[:25]]}]


class UnitMaster(Master):
    key, slug, model, title, plural, icon = "unit", "units", Unit, "Unit", "Units", "rulers"
    fields = [F("name", "Unit name", required=True, unique=True, maxlen=40), F("description", "Description", maxlen=120)]
    columns = [("Unit", "name", "name"), ("Description", None, "description"), ("Products using", None, lambda o: o.products.count()),
               ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields, sort_map, default_sort = ("name", "description"), {"name": "name", "status": "is_active"}, "name"
    detail = [("Unit", "name"), ("Description", "description"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]


class SupplierMaster(Master):
    key, slug, model, title, plural, icon = "supplier", "suppliers", Supplier, "Supplier", "Suppliers", "truck"
    fields = [F("name", "Supplier name", required=True, unique=True), F("contact_person", "Contact person"),
              F("mobile", "Mobile number", "mobile"), F("email", "Email", "email"), F("gstin", "GSTIN", maxlen=15, upper=True),
              F("address", "Address", "textarea", col="col-12"), F("notes", "Supplier notes", "textarea", col="col-12")]
    columns = [("Supplier", "name", "name"), ("Contact", None, "contact_person"), ("Mobile", None, "mobile"), ("Email", None, "email"), ("GSTIN", None, "gstin"),
               ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields, sort_map, default_sort = ("name", "contact_person", "mobile", "email", "gstin"), {"name": "name", "status": "is_active"}, "name"
    detail = [("Supplier", "name"), ("Contact person", "contact_person"), ("Mobile", "mobile"), ("Email", "email"), ("GSTIN", "gstin"), ("Address", "address"),
              ("Notes", "notes"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]

    def validate_extra(self, c, inst, errors):
        g = c.get("gstin")
        if g and not re.fullmatch(r"[0-9A-Z]{15}", g):
            errors["gstin"] = "GSTIN must be 15 letters/digits."

    def related(self, o):
        from inventory.services import supplier_outstanding
        pur = [[p.purchase_number, p.purchase_date.strftime("%d-%m-%Y"), p.get_status_display(), f"₹{p.grand_total:,.2f}", f"₹{p.balance:,.2f}"] for p in o.purchases.all()[:15]]
        return [{"title": f"Purchase history (outstanding balance ₹{supplier_outstanding(o):,.2f})", "headers": ["Purchase", "Date", "Status", "Total", "Balance"], "rows": pur},
                {"title": "Products supplied", "headers": ["Code", "Product"], "rows": [[p.code, p.name] for p in o.products.all()[:25]]}]


class ProductMaster(Master):
    key, slug, model, title, plural, icon = "product", "products", Product, "Product", "Products & Spare Parts", "box-seam"
    select_related = ("category", "unit", "brand", "supplier")
    fields = [F("name", "Product name", required=True, maxlen=200),
              F("code", "Product code / SKU", unique=True, upper=True, maxlen=30, edit_readonly=True, help="Leave blank to auto-generate (PRD-0001). Cannot be changed later."),
              F("category", "Category", "fk", required=True, queryset=active(ProductCategory)), F("product_type", "Product type", "select", required=True, choices=PRODUCT_TYPES),
              F("brand", "Brand", "fk", queryset=active(ROBrand)), F("ro_model", "RO model (required for complete RO units)", "fk", queryset=active(ROModel)),
              F("unit", "Unit of measurement", "fk", required=True, queryset=active(Unit)),
              F("purchase_price", "Purchase price (₹)", "decimal", required=True, min=0, max=10**8, default=Decimal("0")),
              F("selling_price", "Selling price (₹)", "decimal", required=True, min=0, max=10**8, default=Decimal("0")),
              F("tax_rate", "Tax rate (%)", "decimal", required=True, min=0, max=100, default=Decimal("18")),
              F("opening_stock", "Opening stock", "decimal", min=0, max=10**7, default=Decimal("0"), edit_readonly=True, help="Set once at creation; later changes go through purchases/adjustments."),
              F("min_stock_level", "Minimum stock level", "decimal", min=0, max=10**7, default=Decimal("0")),
              F("reorder_level", "Reorder level", "decimal", min=0, max=10**7, default=Decimal("0")),
              F("supplier", "Supplier", "fk", queryset=active(Supplier)),
              F("description", "Description", "textarea", col="col-12"), F("image", "Product image", "image", col="col-12")]
    columns = [("Code", "code", "code"), ("Product", "name", "name"), ("Category", "category", "category.name"), ("Type", "type", lambda o: o.get_product_type_display()),
               ("Stock", "stock", lambda o: f"{o.current_stock:g} {o.unit.name}"), ("Stock status", None, lambda o: o.stock_status, "badge"),
               ("Selling price", "price", lambda o: fmt(o.selling_price)), ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields = ("name", "code", "category__name", "brand__name", "supplier__name")
    sort_map = {"code": "code", "name": "name", "category": "category__name", "type": "product_type", "stock": "current_stock", "price": "selling_price", "status": "is_active"}
    default_sort = "code"
    detail = [("Code", "code"), ("Name", "name"), ("Category", "category.name"), ("Type", lambda o: o.get_product_type_display()), ("Brand", "brand.name"), ("RO model", "ro_model.name"), ("Supplier", "supplier.name"),
              ("Unit", "unit.name"), ("Purchase price", lambda o: fmt(o.purchase_price)), ("Selling price", lambda o: fmt(o.selling_price)), ("Tax rate", lambda o: f"{o.tax_rate:g}%"),
              ("Opening stock", lambda o: f"{o.opening_stock:g}"), ("Current stock", lambda o: f"{o.current_stock:g} {o.unit.name}"), ("Stock status", lambda o: o.stock_status, "badge"),
              ("Minimum stock level", lambda o: f"{o.min_stock_level:g}"), ("Reorder level", lambda o: f"{o.reorder_level:g}"), ("Description", "description"),
              ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]

    def filter_defs(self):
        return [{"name": "category", "label": "Category", "field": "category_id", "choices": [(c.pk, c.name) for c in ProductCategory.objects.order_by("name")]},
                {"name": "type", "label": "Type", "field": "product_type", "choices": PRODUCT_TYPES},
                {"name": "supplier", "label": "Supplier", "field": "supplier_id", "choices": [(s.pk, s.name) for s in Supplier.objects.order_by("name")]},
                {"name": "stock", "label": "Stock", "field": None, "choices": [("ok", "In stock"), ("low", "Low stock"), ("out", "Out of stock")]}]

    def custom_filter(self, qs, request):
        from django.db.models import F as DF
        s = request.GET.get("stock")
        if s == "out":
            return qs.filter(current_stock__lte=0)
        if s == "low":
            return qs.filter(current_stock__gt=0, current_stock__lte=DF("min_stock_level"))
        if s == "ok":
            return qs.filter(current_stock__gt=DF("min_stock_level"))
        return qs

    def validate_extra(self, c, inst, errors):
        if c.get("product_type") == "complete_unit" and not c.get("ro_model") and "ro_model" not in errors:
            errors["ro_model"] = "Select the RO model for a complete RO unit (needed to register machines when sold)."
        if c.get("ro_model") and c.get("product_type") not in (None, "", "complete_unit"):
            errors["ro_model"] = "RO model applies only to complete RO units."
        if c.get("reorder_level") is not None and c.get("min_stock_level") is not None and "reorder_level" not in errors and c["reorder_level"] < c["min_stock_level"]:
            errors["reorder_level"] = "Reorder level should not be below the minimum stock level."

    def before_create(self, c):
        if not c.get("code"):
            c["code"] = next_number("product")
        c["current_stock"] = c.get("opening_stock") or Decimal("0")

    def after_save(self, obj, created, request, previous):
        if created:
            from inventory.services import record_opening
            record_opening(obj, request.user)
        if not created and previous:
            from audit import services as audit
            old_p, new_p = previous.get("purchase_price"), str(obj.purchase_price)
            old_s, new_s = previous.get("selling_price"), str(obj.selling_price)
            if Decimal(str(old_p)) != obj.purchase_price or Decimal(str(old_s)) != obj.selling_price:
                audit.log("product", "price_changed", request=request, record_ref=obj.code,
                          previous={"purchase_price": str(old_p), "selling_price": str(old_s)}, updated={"purchase_price": new_p, "selling_price": new_s})


class ServiceMasterDef(Master):
    key, slug, model, title, plural, icon = "service", "services", ServiceMaster, "Service", "Services", "tools"
    fields = [F("name", "Service name", required=True, unique=True), F("code", "Service code", required=True, unique=True, upper=True, maxlen=30),
              F("standard_charge", "Standard service charge (₹)", "decimal", required=True, min=0, max=10**7, default=Decimal("0")),
              F("estimated_duration_minutes", "Estimated duration (minutes)", "int", required=True, min=1, max=1440, default=60),
              F("default_maintenance_interval_days", "Default maintenance interval (days, optional)", "int", min=1, max=3650, default=None),
              F("applicable_ro_types", "Applicable RO types (none = all)", "multi", choices=RO_TYPES, col="col-12"),
              F("description", "Description", "textarea", col="col-12"),
              F("show_on_website", "Show on public website", "bool", default=True)]
    columns = [("Code", "code", "code"), ("Service", "name", "name"), ("Charge", "charge", lambda o: fmt(o.standard_charge)),
               ("Duration", None, lambda o: f"{o.estimated_duration_minutes} min"), ("Applicable to", None, "applicable_labels"),
               ("On website", None, lambda o: "Yes" if o.show_on_website else "No"), ("Status", "status", lambda o: "Active" if o.is_active else "Inactive", "badge")]
    search_fields, default_sort = ("name", "code", "description"), "name"
    sort_map = {"code": "code", "name": "name", "charge": "standard_charge", "status": "is_active"}
    detail = [("Service", "name"), ("Code", "code"), ("Standard charge", lambda o: fmt(o.standard_charge)), ("Estimated duration", lambda o: f"{o.estimated_duration_minutes} minutes"),
              ("Applicable RO types", "applicable_labels"), ("Default maintenance interval", lambda o: f"{o.default_maintenance_interval_days} days" if o.default_maintenance_interval_days else None),
              ("Description", "description"), ("Shown on website", lambda o: "Yes" if o.show_on_website else "No"), ("Status", lambda o: "Active" if o.is_active else "Inactive", "badge")]


MASTERS = [BrandMaster(), ModelMaster(), CategoryMaster(), ProductMaster(), UnitMaster(), ServiceMasterDef(), SupplierMaster()]
