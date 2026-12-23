"""Report definitions (PDF §22). Each report returns columns, rows and totals computed from the SAME rows it shows,
so what is printed/exported always equals the underlying records."""
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, F, Q, Sum
from django.utils import timezone

ZERO = Decimal("0")
REGISTRY = OrderedDict()
GROUPS = ["Customer", "Inventory", "Sales", "Service", "Maintenance", "Financial", "Technician"]


class Report:
    def __init__(self, key, title, group, filters, func, doc=""):
        self.key, self.title, self.group, self.filters, self.func, self.doc = key, title, group, tuple(filters), func, doc


def report(key, title, group, filters=("date",), doc=""):
    def deco(fn):
        REGISTRY[key] = Report(key, title, group, filters, fn, doc or (fn.__doc__ or ""))
        return fn
    return deco


class Filters:
    def __init__(self, g):
        from core.validators import parse_date
        i = lambda k: int(str(g.get(k, ""))) if str(g.get(k, "")).isdigit() else None
        self.date_from, self.date_to = parse_date(g.get("date_from", "")), parse_date(g.get("date_to", ""))
        self.customer, self.technician, self.product, self.category, self.supplier = i("customer"), i("technician"), i("product"), i("category"), i("supplier")
        self.status, self.method = str(g.get("status", "")), str(g.get("method", ""))

    def describe(self):
        bits = []
        if self.date_from or self.date_to:
            bits.append(f"{self.date_from:%d-%m-%Y}" if self.date_from else "start")
            bits[-1] += f" to {self.date_to:%d-%m-%Y}" if self.date_to else " onwards"
        for k in ("customer", "technician", "product", "category", "supplier", "status", "method"):
            if getattr(self, k):
                bits.append(f"{k}={getattr(self, k)}")
        return "; ".join(bits) or "no filters"


def rng(qs, f, field, dt=False):
    sfx = "__date" if dt else ""
    if f.date_from:
        qs = qs.filter(**{f"{field}{sfx}__gte": f.date_from})
    if f.date_to:
        qs = qs.filter(**{f"{field}{sfx}__lte": f.date_to})
    return qs


def money(qs_or_list, getter):
    return sum((getter(x) for x in qs_or_list), ZERO)


def result(columns, rows, totals=None, note=""):
    return {"columns": columns, "rows": rows, "totals": totals, "note": note}


def total_row(columns, rows, label="Total", sum_kinds=("money", "num", "int")):
    """Totals for numeric columns computed from the very rows displayed."""
    out = [None] * len(columns)
    out[0] = label
    for idx, (_, kind) in enumerate(columns):
        if idx and kind in sum_kinds:
            out[idx] = sum((r[idx] or 0 for r in rows), ZERO if kind != "int" else 0)
    return out


def today():
    return timezone.localdate()


def ld(dt):
    return timezone.localtime(dt).date() if dt else None


# ======================================================================== CUSTOMER
@report("customer_list", "Customer List", "Customer", ("status", "date"), "All customers; date range applies to registration date.")
def customer_list(f):
    from customers.models import Customer
    qs = rng(Customer.objects.annotate(units=Count("ro_units")), f, "registration_date")
    if f.status in ("active", "inactive"):
        qs = qs.filter(status=f.status)
    cols = [("Customer ID", "text"), ("Name", "text"), ("Mobile", "text"), ("Email", "text"), ("City", "text"), ("Registered", "date"), ("Status", "text"), ("RO units", "int")]
    rows = [[c.customer_id, c.name, c.mobile, c.email or "", c.city, c.registration_date, c.get_status_display(), c.units] for c in qs.order_by("customer_id")]
    return result(cols, rows, total_row(cols, rows, f"{len(rows)} customer(s)"))


@report("new_customers", "New Customer Registrations", "Customer", ("date",))
def new_customers(f):
    from customers.models import Customer
    qs = rng(Customer.objects.all(), f, "registration_date").order_by("registration_date", "id")
    cols = [("Customer ID", "text"), ("Name", "text"), ("Mobile", "text"), ("City", "text"), ("Registered", "date"), ("Portal login", "text")]
    rows = [[c.customer_id, c.name, c.mobile, c.city, c.registration_date, "Yes" if c.user_id else "No"] for c in qs]
    return result(cols, rows, [f"{len(rows)} registration(s)"] + [None] * 5)


@report("customer_purchases", "Customer Purchase History", "Customer", ("customer", "date"))
def customer_purchases(f):
    from sales.models import Sale
    qs = rng(Sale.objects.filter(status="confirmed").select_related("customer", "invoice"), f, "sale_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    cols = [("Sale No.", "text"), ("Date", "date"), ("Customer", "text"), ("Invoice", "text"), ("Total", "money"), ("Paid", "money"), ("Outstanding", "money")]
    rows = [[s.sale_number, s.sale_date, s.customer.name, s.invoice.invoice_number, s.grand_total, s.invoice.paid_amount, s.invoice.outstanding] for s in qs.order_by("customer__name", "sale_date")]
    return result(cols, rows, total_row(cols, rows))


@report("customer_service_history", "Customer Service History", "Customer", ("customer", "date"))
def customer_service_history(f):
    from service.models import ServiceJob
    qs = rng(ServiceJob.objects.filter(status="completed").select_related("customer", "ro_unit", "technician__profile"), f, "completed_at", dt=True)
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    cols = [("Job", "text"), ("Date", "date"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Technician", "text"), ("Work performed", "text")]
    rows = [[j.job_number, ld(j.completed_at), j.customer.name, j.ro_unit.unit_id, j.get_job_type_display(), j.technician.profile.full_name, j.work_performed[:120]] for j in qs.order_by("customer__name", "completed_at")]
    return result(cols, rows, [f"{len(rows)} service(s)"] + [None] * 6)


def _open_invoices(f=None):
    from billing.models import Invoice
    qs = Invoice.objects.filter(status__in=["issued", "partially_paid", "overdue"]).select_related("customer")
    if f and f.customer:
        qs = qs.filter(customer_id=f.customer)
    return qs


@report("customer_outstanding", "Customer Outstanding Balances", "Customer", ("customer",))
def customer_outstanding(f):
    agg = defaultdict(lambda: [0, ZERO, ZERO, ZERO, None])
    for i in _open_invoices(f):
        a = agg[i.customer_id]
        a[0] += 1; a[1] += i.grand_total; a[2] += i.paid_amount + i.adjustment_amount; a[3] += i.outstanding; a[4] = i.customer
    cols = [("Customer", "text"), ("Mobile", "text"), ("Open invoices", "int"), ("Billed", "money"), ("Paid / credited", "money"), ("Outstanding", "money")]
    rows = sorted(([a[4].name, a[4].mobile, a[0], a[1], a[2], a[3]] for a in agg.values()), key=lambda r: -r[5])
    return result(cols, rows, total_row(cols, rows))


# ======================================================================== INVENTORY
def _products(f, active=True):
    from masters.models import Product
    qs = Product.objects.select_related("category", "unit", "supplier")
    if active:
        qs = qs.filter(is_active=True)
    if f.category:
        qs = qs.filter(category_id=f.category)
    if f.supplier:
        qs = qs.filter(supplier_id=f.supplier)
    if f.product:
        qs = qs.filter(pk=f.product)
    return qs


@report("stock_current", "Current Stock Report", "Inventory", ("category", "supplier", "product"))
def stock_current(f):
    from inventory.services import products_with_available
    qs = products_with_available(_products(f)).order_by("code")
    cols = [("Code", "text"), ("Product", "text"), ("Category", "text"), ("Unit", "text"), ("Physical stock", "num"), ("Reserved", "num"), ("Available", "num"), ("Minimum", "num"), ("Status", "text")]
    rows = [[p.code, p.name, p.category.name, p.unit.name, p.current_stock, p.reserved, p.available, p.min_stock_level, p.stock_status] for p in qs]
    return result(cols, rows, [f"{len(rows)} product(s)"] + [None] * 8, "Quantities are in each product's own unit, so they are not added together.")


@report("stock_low", "Low Stock Report", "Inventory", ("category", "supplier"))
def stock_low(f):
    from inventory.services import low_stock_products
    qs = low_stock_products(_products(f)).order_by("available")
    cols = [("Code", "text"), ("Product", "text"), ("Category", "text"), ("Supplier", "text"), ("Available", "num"), ("Minimum", "num"), ("Reorder level", "num")]
    rows = [[p.code, p.name, p.category.name, p.supplier.name if p.supplier else "", p.available, p.min_stock_level, p.reorder_level] for p in qs]
    return result(cols, rows, [f"{len(rows)} item(s)"] + [None] * 6)


@report("stock_out", "Out-of-Stock Report", "Inventory", ("category", "supplier"))
def stock_out(f):
    qs = _products(f).filter(current_stock__lte=0).order_by("code")
    cols = [("Code", "text"), ("Product", "text"), ("Category", "text"), ("Supplier", "text"), ("Reorder level", "num")]
    rows = [[p.code, p.name, p.category.name, p.supplier.name if p.supplier else "", p.reorder_level] for p in qs]
    return result(cols, rows, [f"{len(rows)} item(s)"] + [None] * 4)


@report("stock_movement", "Stock Movement Report", "Inventory", ("product", "category", "status", "date"), "Status filter = transaction type (e.g. purchase_inward, sale_outward).")
def stock_movement(f):
    from inventory.models import StockTransaction
    qs = rng(StockTransaction.objects.select_related("product"), f, "txn_date", dt=True)
    if f.product:
        qs = qs.filter(product_id=f.product)
    if f.category:
        qs = qs.filter(product__category_id=f.category)
    if f.status:
        qs = qs.filter(txn_type=f.status)
    cols = [("Txn No.", "text"), ("Date", "date"), ("Product", "text"), ("Type", "text"), ("Reference", "text"), ("Qty in", "num"), ("Qty out", "num"), ("Balance", "num")]
    rows = [[t.txn_number, ld(t.txn_date), f"{t.product.code} {t.product.name}", t.get_txn_type_display(), f"{t.reference_type} {t.reference_number}".strip(), t.qty_in, t.qty_out, t.new_balance]
            for t in qs.order_by("txn_date", "id")]
    tr = total_row(cols, rows); tr[7] = None
    return result(cols, rows, tr)


@report("stock_valuation", "Stock Valuation Report", "Inventory", ("category", "supplier"))
def stock_valuation(f):
    qs = _products(f).order_by("code")
    cols = [("Code", "text"), ("Product", "text"), ("Category", "text"), ("Stock", "num"), ("Purchase price", "money"), ("Stock value", "money")]
    rows = [[p.code, p.name, p.category.name, p.current_stock, p.purchase_price, (p.current_stock * p.purchase_price).quantize(Decimal("0.01"))] for p in qs]
    tr = total_row(cols, rows); tr[3] = tr[4] = None
    return result(cols, rows, tr)


@report("consumption", "Spare-Part Consumption Report", "Inventory", ("product", "category", "date"))
def consumption(f):
    from inventory.models import StockTransaction
    qs = rng(StockTransaction.objects.filter(txn_type__in=StockTransaction.CONSUMPTION).select_related("product"), f, "txn_date", dt=True)
    if f.product:
        qs = qs.filter(product_id=f.product)
    if f.category:
        qs = qs.filter(product__category_id=f.category)
    agg = qs.values("product__code", "product__name").annotate(q=Sum("qty_out"), n=Count("id")).order_by("-q")
    cols = [("Code", "text"), ("Product", "text"), ("Quantity consumed", "num"), ("Issues", "int")]
    rows = [[a["product__code"], a["product__name"], a["q"], a["n"]] for a in agg]
    return result(cols, rows, total_row(cols, rows, f"{len(rows)} part(s)"), "Installation, repair and filter-replacement consumption.")


@report("purchase_history", "Purchase History", "Inventory", ("supplier", "date"))
def purchase_history(f):
    from inventory.models import Purchase
    qs = rng(Purchase.objects.filter(status="confirmed").select_related("supplier"), f, "purchase_date")
    if f.supplier:
        qs = qs.filter(supplier_id=f.supplier)
    cols = [("Purchase No.", "text"), ("Date", "date"), ("Supplier", "text"), ("Supplier invoice", "text"), ("Total", "money"), ("Paid", "money"), ("Returned", "money"), ("Balance", "money")]
    rows = [[p.purchase_number, p.purchase_date, p.supplier.name, p.supplier_invoice_number, p.grand_total, p.paid_amount, p.returned_amount, p.balance] for p in qs.order_by("purchase_date", "id")]
    return result(cols, rows, total_row(cols, rows))


@report("supplier_purchases", "Supplier-Wise Purchase Report", "Inventory", ("supplier", "date"))
def supplier_purchases(f):
    from inventory.models import Purchase
    qs = rng(Purchase.objects.filter(status="confirmed").select_related("supplier"), f, "purchase_date")
    if f.supplier:
        qs = qs.filter(supplier_id=f.supplier)
    agg = defaultdict(lambda: [0, ZERO, ZERO, ZERO, ZERO])
    names = {}
    for p in qs:
        a = agg[p.supplier_id]; names[p.supplier_id] = p.supplier.name
        a[0] += 1; a[1] += p.grand_total; a[2] += p.paid_amount; a[3] += p.returned_amount; a[4] += p.balance
    cols = [("Supplier", "text"), ("Purchases", "int"), ("Total", "money"), ("Paid", "money"), ("Returned", "money"), ("Outstanding", "money")]
    rows = sorted(([names[k], *v] for k, v in agg.items()), key=lambda r: r[0])
    return result(cols, rows, total_row(cols, rows))


# ======================================================================== SALES
def _sales(f):
    from sales.models import Sale
    qs = rng(Sale.objects.filter(status="confirmed").select_related("customer", "invoice"), f, "sale_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    return qs


@report("sales_daily", "Daily Sales", "Sales", ("date",))
def sales_daily(f):
    agg = defaultdict(lambda: [0, ZERO, ZERO, ZERO, ZERO])
    for s in _sales(f):
        a = agg[s.sale_date]; a[0] += 1; a[1] += s.subtotal; a[2] += s.discount_total; a[3] += s.tax_total; a[4] += s.grand_total
    cols = [("Date", "date"), ("Sales", "int"), ("Subtotal", "money"), ("Discount", "money"), ("Tax", "money"), ("Total", "money")]
    rows = [[d, *v] for d, v in sorted(agg.items())]
    return result(cols, rows, total_row(cols, rows))


@report("sales_monthly", "Monthly Sales", "Sales", ("date",))
def sales_monthly(f):
    agg = defaultdict(lambda: [0, ZERO, ZERO, ZERO])
    for s in _sales(f):
        a = agg[s.sale_date.strftime("%Y-%m")]; a[0] += 1; a[1] += s.subtotal; a[2] += s.tax_total; a[3] += s.grand_total
    cols = [("Month", "text"), ("Sales", "int"), ("Subtotal", "money"), ("Tax", "money"), ("Total", "money")]
    rows = [[m, *v] for m, v in sorted(agg.items())]
    return result(cols, rows, total_row(cols, rows))


@report("sales_range", "Date-Range Sales", "Sales", ("customer", "date"))
def sales_range(f):
    cols = [("Sale No.", "text"), ("Date", "date"), ("Customer", "text"), ("Invoice", "text"), ("Subtotal", "money"), ("Discount", "money"), ("Tax", "money"), ("Total", "money")]
    rows = [[s.sale_number, s.sale_date, s.customer.name, s.invoice.invoice_number, s.subtotal, s.discount_total, s.tax_total, s.grand_total] for s in _sales(f).order_by("sale_date", "id")]
    return result(cols, rows, total_row(cols, rows))


@report("sales_product", "Product-Wise Sales", "Sales", ("product", "category", "date"))
def sales_product(f):
    from sales.models import SaleItem
    qs = SaleItem.objects.filter(sale__status="confirmed").select_related("product", "sale")
    qs = rng(qs, f, "sale__sale_date")
    if f.product:
        qs = qs.filter(product_id=f.product)
    if f.category:
        qs = qs.filter(product__category_id=f.category)
    agg = defaultdict(lambda: [ZERO, ZERO]); info = {}
    for i in qs:
        a = agg[i.product_id]; info[i.product_id] = (i.product.code, i.product.name); a[0] += i.quantity; a[1] += i.line_total
    cols = [("Code", "text"), ("Product", "text"), ("Quantity sold", "num"), ("Sales value (incl. tax)", "money")]
    rows = sorted(([*info[k], v[0], v[1]] for k, v in agg.items()), key=lambda r: -r[3])
    tr = total_row(cols, rows); tr[2] = None
    return result(cols, rows, tr)


@report("sales_customer", "Customer-Wise Sales", "Sales", ("customer", "date"))
def sales_customer(f):
    agg = defaultdict(lambda: [0, ZERO, ZERO]); names = {}
    for s in _sales(f):
        a = agg[s.customer_id]; names[s.customer_id] = s.customer.name; a[0] += 1; a[1] += s.grand_total; a[2] += s.invoice.outstanding
    cols = [("Customer", "text"), ("Sales", "int"), ("Total", "money"), ("Outstanding", "money")]
    rows = sorted(([names[k], *v] for k, v in agg.items()), key=lambda r: -r[2])
    return result(cols, rows, total_row(cols, rows))


def _invoice_rows(qs):
    cols = [("Invoice", "text"), ("Date", "date"), ("Customer", "text"), ("Total", "money"), ("Paid", "money"), ("Credits", "money"), ("Outstanding", "money"), ("Status", "text")]
    rows = [[i.invoice_number, i.invoice_date, i.customer.name, i.grand_total, i.paid_amount, i.adjustment_amount, i.outstanding, i.get_status_display()] for i in qs.order_by("invoice_date", "id")]
    return cols, rows


@report("sales_revenue", "Sales Revenue", "Sales", ("customer", "date"), "Sales invoices (excluding cancelled).")
def sales_revenue(f):
    from billing.models import Invoice
    qs = rng(Invoice.objects.filter(invoice_type="sale").exclude(status__in=["draft", "cancelled"]).select_related("customer"), f, "invoice_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    cols, rows = _invoice_rows(qs)
    return result(cols, rows, total_row(cols, rows))


@report("sales_outstanding", "Outstanding Sales Invoices", "Sales", ("customer", "date"))
def sales_outstanding(f):
    qs = rng(_open_invoices(f).filter(invoice_type="sale"), f, "invoice_date")
    cols, rows = _invoice_rows(qs)
    return result(cols, rows, total_row(cols, rows))


# ======================================================================== SERVICE
def _jobs(f, date_field="scheduled_date", dt=False):
    from service.models import ServiceJob
    qs = rng(ServiceJob.objects.select_related("customer", "ro_unit", "technician__profile"), f, date_field, dt=dt)
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    if f.technician:
        qs = qs.filter(technician_id=f.technician)
    return qs


def _job_cols():
    return [("Job", "text"), ("Scheduled", "date"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Technician", "text"), ("Status", "text")]


def _job_row(j):
    return [j.job_number, j.scheduled_date, j.customer.name, j.ro_unit.unit_id, j.get_job_type_display(), j.technician.profile.full_name, j.get_status_display()]


@report("service_requests", "Service Request Report", "Service", ("customer", "status", "date"))
def service_requests(f):
    from service.models import ServiceRequest
    qs = rng(ServiceRequest.objects.select_related("customer", "ro_unit"), f, "request_date", dt=True)
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    if f.status:
        qs = qs.filter(status=f.status)
    cols = [("Request", "text"), ("Date", "date"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Priority", "text"), ("Coverage", "text"), ("Status", "text")]
    rows = [[r.request_number, ld(r.request_date), r.customer.name, r.ro_unit.unit_id, r.get_request_type_display(), r.get_priority_display(), r.get_coverage_display(), r.get_status_display()] for r in qs.order_by("request_date")]
    return result(cols, rows, [f"{len(rows)} request(s)"] + [None] * 7)


@report("pending_service", "Pending Service Report", "Service", ("customer",))
def pending_service(f):
    from service.models import ServiceRequest
    qs = ServiceRequest.objects.filter(status__in=["new", "under_review", "approved", "assigned", "in_progress", "waiting_customer", "waiting_spare_parts"]).select_related("customer", "ro_unit")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    cols = [("Request", "text"), ("Raised", "date"), ("Age (days)", "int"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Priority", "text"), ("Status", "text")]
    rows = [[r.request_number, ld(r.request_date), (today() - ld(r.request_date)).days, r.customer.name, r.ro_unit.unit_id, r.get_request_type_display(), r.get_priority_display(), r.get_status_display()] for r in qs.order_by("request_date")]
    return result(cols, rows, [f"{len(rows)} pending"] + [None] * 7)


@report("completed_service", "Completed Service Report", "Service", ("customer", "technician", "date"))
def completed_service(f):
    qs = _jobs(f, "completed_at", dt=True).filter(status="completed")
    cols = [("Job", "text"), ("Completed", "date"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Technician", "text"), ("Coverage", "text")]
    rows = [[j.job_number, ld(j.completed_at), j.customer.name, j.ro_unit.unit_id, j.get_job_type_display(), j.technician.profile.full_name, j.get_coverage_display()] for j in qs.order_by("completed_at")]
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("repair_history", "Repair History", "Service", ("customer", "technician", "date"))
def repair_history(f):
    qs = _jobs(f, "completed_at", dt=True).filter(status="completed", job_type="repair").prefetch_related("spare_parts__product")
    cols = [("Job", "text"), ("Completed", "date"), ("Customer", "text"), ("Machine", "text"), ("Diagnosis", "text"), ("Parts used", "text"), ("Coverage", "text")]
    rows = [[j.job_number, ld(j.completed_at), j.customer.name, j.ro_unit.unit_id, j.diagnosis[:80], ", ".join(f"{p.product.name} x{p.quantity:g}" for p in j.spare_parts.all()), j.get_coverage_display()] for j in qs.order_by("completed_at")]
    return result(cols, rows, [f"{len(rows)} repair(s)"] + [None] * 6)


def _replacements(f):
    from maintenance.models import ComponentReplacementHistory
    qs = rng(ComponentReplacementHistory.objects.select_related("ro_unit__customer", "component_type", "technician__profile", "service_job"), f, "replacement_date")
    if f.customer:
        qs = qs.filter(ro_unit__customer_id=f.customer)
    if f.technician:
        qs = qs.filter(technician_id=f.technician)
    return qs


@report("filter_replacements", "Filter Replacement Report", "Service", ("customer", "technician", "date"))
def filter_replacements(f):
    cols = [("Date", "date"), ("Customer", "text"), ("Machine", "text"), ("Component", "text"), ("Qty", "num"), ("Technician", "text"), ("Job", "text"), ("Next due", "date")]
    rows = [[h.replacement_date, h.ro_unit.customer.name, h.ro_unit.unit_id, h.component_type.name, h.quantity, h.technician.profile.full_name if h.technician else "", h.service_job.job_number if h.service_job else "", h.next_replacement_date]
            for h in _replacements(f).order_by("replacement_date", "id")]
    tr = total_row(cols, rows)
    return result(cols, rows, tr)


@report("technician_jobs", "Technician-Wise Jobs", "Service", ("technician", "date"))
def technician_jobs(f):
    from service.models import ServiceJob
    agg = defaultdict(lambda: [0, 0, 0, 0]); names = {}
    for j in _jobs(f):
        a = agg[j.technician_id]; names[j.technician_id] = j.technician.profile.full_name
        a[0] += 1
        if j.status == "completed": a[1] += 1
        elif j.status == "cancelled": a[3] += 1
        else: a[2] += 1
    cols = [("Technician", "text"), ("Assigned", "int"), ("Completed", "int"), ("Pending / open", "int"), ("Cancelled", "int")]
    rows = sorted(([names[k], *v] for k, v in agg.items()), key=lambda r: r[0])
    return result(cols, rows, total_row(cols, rows))


def _service_invoices(f):
    from billing.models import Invoice
    qs = rng(Invoice.objects.filter(invoice_type="service").exclude(status__in=["draft", "cancelled"]).select_related("customer", "service_job"), f, "invoice_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    return qs


@report("service_revenue", "Service Revenue Report", "Service", ("customer", "date"))
def service_revenue(f):
    cols, rows = _invoice_rows(_service_invoices(f))
    return result(cols, rows, total_row(cols, rows))


@report("warranty_services", "Warranty Service Report", "Service", ("customer", "technician", "date"))
def warranty_services(f):
    qs = _jobs(f, "completed_at", dt=True).filter(status="completed", coverage="warranty").prefetch_related("spare_parts__product")
    cols = [("Job", "text"), ("Completed", "date"), ("Customer", "text"), ("Machine", "text"), ("Technician", "text"), ("Parts value (not billed)", "money")]
    rows = [[j.job_number, ld(j.completed_at), j.customer.name, j.ro_unit.unit_id, j.technician.profile.full_name, sum((p.product.selling_price * p.quantity for p in j.spare_parts.all()), ZERO)] for j in qs.order_by("completed_at")]
    return result(cols, rows, total_row(cols, rows), "Parts consumed under warranty are not charged to the customer.")


# ======================================================================== MAINTENANCE
def _schedules(f, default_forward=None):
    from maintenance.models import MaintenanceSchedule
    qs = MaintenanceSchedule.objects.filter(status="scheduled").select_related("ro_unit__customer", "component_type")
    if f.customer:
        qs = qs.filter(ro_unit__customer_id=f.customer)
    return qs


def _sched_rows(qs):
    cols = [("Maintenance No.", "text"), ("Customer", "text"), ("Mobile", "text"), ("Machine", "text"), ("Component", "text"), ("Due date", "date"), ("Days", "int")]
    rows = [[s.maintenance_number, s.ro_unit.customer.name, s.ro_unit.customer.mobile, s.ro_unit.unit_id, s.component_type.name, s.due_date, (s.due_date - today()).days] for s in qs.order_by("due_date")]
    return cols, rows


@report("upcoming_filters", "Upcoming Filter Replacement", "Maintenance", ("customer", "date"), "Defaults to the next 30 days when no dates are chosen.")
def upcoming_filters(f):
    qs = _schedules(f)
    qs = rng(qs, f, "due_date") if (f.date_from or f.date_to) else qs.filter(due_date__gte=today(), due_date__lte=today() + timedelta(days=30))
    cols, rows = _sched_rows(qs)
    return result(cols, rows, [f"{len(rows)} due"] + [None] * 6)


@report("overdue_maintenance", "Overdue Maintenance", "Maintenance", ("customer",))
def overdue_maintenance(f):
    cols, rows = _sched_rows(_schedules(f).filter(due_date__lt=today()))
    return result(cols, rows, [f"{len(rows)} overdue"] + [None] * 6)


@report("machine_maintenance", "Machine-Wise Maintenance History", "Maintenance", ("customer", "date"))
def machine_maintenance(f):
    cols = [("Machine", "text"), ("Customer", "text"), ("Component", "text"), ("Replaced on", "date"), ("Previous", "date"), ("Technician", "text"), ("Job", "text"), ("Next due", "date")]
    rows = [[h.ro_unit.unit_id, h.ro_unit.customer.name, h.component_type.name, h.replacement_date, h.previous_replacement_date, h.technician.profile.full_name if h.technician else "", h.service_job.job_number if h.service_job else "", h.next_replacement_date]
            for h in _replacements(f).order_by("ro_unit__unit_id", "replacement_date")]
    return result(cols, rows, [f"{len(rows)} replacement(s)"] + [None] * 7)


@report("component_replacements", "Component Replacement History", "Maintenance", ("customer", "technician", "date"))
def component_replacements(f):
    agg = defaultdict(lambda: [0, ZERO])
    for h in _replacements(f):
        a = agg[h.component_type.name]; a[0] += 1; a[1] += h.quantity
    cols = [("Component", "text"), ("Replacements", "int"), ("Quantity", "num")]
    rows = sorted(([k, *v] for k, v in agg.items()), key=lambda r: -r[1])
    return result(cols, rows, total_row(cols, rows))


@report("warranty_expiry", "Warranty Expiration Report", "Maintenance", ("customer", "date"), "Defaults to warranties ending within the next 60 days.")
def warranty_expiry(f):
    from machines.models import Warranty
    qs = Warranty.objects.filter(is_voided=False, end_date__isnull=False).select_related("customer", "ro_unit")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    qs = rng(qs, f, "end_date") if (f.date_from or f.date_to) else qs.filter(end_date__gte=today(), end_date__lte=today() + timedelta(days=60))
    cols = [("Warranty", "text"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Start", "date"), ("End", "date"), ("Days left", "int"), ("Status", "text")]
    rows = [[w.warranty_number, w.customer.name, w.ro_unit.unit_id, w.get_warranty_type_display(), w.start_date, w.end_date, (w.end_date - today()).days, w.status_label] for w in qs.order_by("end_date")]
    return result(cols, rows, [f"{len(rows)} warranty(ies)"] + [None] * 7)


# ======================================================================== FINANCIAL
def _payments(f, **flt):
    from billing.models import Payment
    qs = rng(Payment.objects.filter(**flt).select_related("customer", "invoice"), f, "payment_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    return qs


def _pay_rows(qs):
    cols = [("Payment", "text"), ("Date", "date"), ("Customer", "text"), ("Invoice", "text"), ("Method", "text"), ("Reference", "text"), ("Status", "text"), ("Amount", "money")]
    rows = [[p.payment_number, p.payment_date, p.customer.name, p.invoice.invoice_number, p.get_method_display(), p.transaction_reference, p.get_status_display(), p.amount] for p in qs.order_by("payment_date", "id")]
    return cols, rows


@report("payment_collection", "Payment Collection Report", "Financial", ("customer", "method", "date"), "Successful payments only.")
def payment_collection(f):
    qs = _payments(f, status="success")
    if f.method:
        qs = qs.filter(method=f.method)
    cols, rows = _pay_rows(qs)
    return result(cols, rows, total_row(cols, rows))


@report("outstanding_payments", "Outstanding Payment Report", "Financial", ("customer",))
def outstanding_payments(f):
    qs = _open_invoices(f)
    cols = [("Invoice", "text"), ("Type", "text"), ("Customer", "text"), ("Due date", "date"), ("Total", "money"), ("Paid", "money"), ("Credits", "money"), ("Outstanding", "money"), ("Status", "text")]
    rows = [[i.invoice_number, i.get_invoice_type_display(), i.customer.name, i.due_date, i.grand_total, i.paid_amount, i.adjustment_amount, i.outstanding, i.get_status_display()] for i in qs.order_by("due_date")]
    return result(cols, rows, total_row(cols, rows))


@report("invoice_payments", "Invoice-Wise Payment Report", "Financial", ("customer", "date"))
def invoice_payments(f):
    from billing.models import Invoice
    qs = rng(Invoice.objects.exclude(status__in=["draft", "cancelled"]).select_related("customer").annotate(npay=Count("payments", filter=Q(payments__status="success"))), f, "invoice_date")
    if f.customer:
        qs = qs.filter(customer_id=f.customer)
    cols = [("Invoice", "text"), ("Customer", "text"), ("Date", "date"), ("Total", "money"), ("Paid", "money"), ("Credits", "money"), ("Outstanding", "money"), ("Payments", "int")]
    rows = [[i.invoice_number, i.customer.name, i.invoice_date, i.grand_total, i.paid_amount, i.adjustment_amount, i.outstanding, i.npay] for i in qs.order_by("invoice_date", "id")]
    return result(cols, rows, total_row(cols, rows))


@report("cash_collection", "Cash Collection Report", "Financial", ("customer", "date"))
def cash_collection(f):
    cols, rows = _pay_rows(_payments(f, status="success", method="cash"))
    return result(cols, rows, total_row(cols, rows))


@report("online_payments", "Online Payment Report", "Financial", ("customer", "date"), "UPI / card / net banking (simulated) and MockGateway. Totals count successful payments only.")
def online_payments(f):
    qs = _payments(f, method__in=["upi", "card", "net_banking", "mock_gateway"])
    cols, rows = _pay_rows(qs)
    tr = [f"Successful total ({sum(1 for r in rows if r[6] == 'Success')} payment(s))"] + [None] * 6 + [sum((r[7] for r in rows if r[6] == "Success"), ZERO)]
    return result(cols, rows, tr)


@report("revenue_summary", "Sales and Service Revenue Summary", "Financial", ("date",), "Invoiced amounts per month and payments collected in the same month.")
def revenue_summary(f):
    from billing.models import Invoice, Payment
    agg = defaultdict(lambda: [ZERO, ZERO, ZERO, ZERO])
    for i in rng(Invoice.objects.exclude(status__in=["draft", "cancelled"]), f, "invoice_date"):
        a = agg[i.invoice_date.strftime("%Y-%m")]
        a[0 if i.invoice_type == "sale" else 1] += i.grand_total; a[2] += i.grand_total
    for p in rng(Payment.objects.filter(status="success"), f, "payment_date"):
        agg[p.payment_date.strftime("%Y-%m")][3] += p.amount
    cols = [("Month", "text"), ("Sales invoiced", "money"), ("Service invoiced", "money"), ("Total invoiced", "money"), ("Collected", "money")]
    rows = [[m, *v] for m, v in sorted(agg.items())]
    return result(cols, rows, total_row(cols, rows))


# ======================================================================== TECHNICIAN
def _tech_job_report(f, statuses, date_field="scheduled_date", dt=False):
    qs = _jobs(f, date_field, dt).filter(status__in=statuses).order_by("technician__profile__full_name", "scheduled_date")
    return _job_cols(), [_job_row(j) for j in qs]


@report("tech_assigned", "Assigned Jobs", "Technician", ("technician", "customer", "date"))
def tech_assigned(f):
    cols = _job_cols(); rows = [_job_row(j) for j in _jobs(f).order_by("technician__profile__full_name", "scheduled_date")]
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("tech_completed", "Completed Jobs", "Technician", ("technician", "customer", "date"))
def tech_completed(f):
    cols, rows = _tech_job_report(f, ["completed"], "completed_at", True)
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("tech_pending", "Pending Jobs", "Technician", ("technician", "customer"))
def tech_pending(f):
    cols, rows = _tech_job_report(f, ["assigned", "accepted", "in_progress", "on_hold", "waiting_spare_parts", "waiting_customer", "submitted_for_review", "rejected_for_rework"])
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("tech_cancelled", "Cancelled Jobs", "Technician", ("technician", "customer", "date"))
def tech_cancelled(f):
    cols, rows = _tech_job_report(f, ["cancelled"])
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("tech_history", "Technician-Wise Service History", "Technician", ("technician", "date"))
def tech_history(f):
    qs = _jobs(f, "completed_at", True).filter(status="completed").prefetch_related("spare_parts__product").order_by("technician__profile__full_name", "completed_at")
    cols = [("Technician", "text"), ("Job", "text"), ("Completed", "date"), ("Customer", "text"), ("Machine", "text"), ("Type", "text"), ("Parts used", "text")]
    rows = [[j.technician.profile.full_name, j.job_number, ld(j.completed_at), j.customer.name, j.ro_unit.unit_id, j.get_job_type_display(), ", ".join(f"{p.product.name} x{p.quantity:g}" for p in j.spare_parts.all())] for j in qs]
    return result(cols, rows, [f"{len(rows)} job(s)"] + [None] * 6)


@report("job_performance", "Job Completion Performance", "Technician", ("technician", "date"), "Average days = completion date minus scheduled date, for completed jobs.")
def job_performance(f):
    agg = defaultdict(lambda: [0, 0, []]); names = {}
    for j in _jobs(f):
        a = agg[j.technician_id]; names[j.technician_id] = j.technician.profile.full_name; a[0] += 1
        if j.status == "completed":
            a[1] += 1; a[2].append((ld(j.completed_at) - j.scheduled_date).days)
    cols = [("Technician", "text"), ("Assigned", "int"), ("Completed", "int"), ("Completion rate %", "num"), ("Avg days to complete", "num")]
    rows = [[names[k], v[0], v[1], (Decimal(v[1]) * 100 / v[0]).quantize(Decimal("0.1")) if v[0] else ZERO, (Decimal(sum(v[2])) / len(v[2])).quantize(Decimal("0.1")) if v[2] else ZERO] for k, v in sorted(agg.items(), key=lambda kv: names[kv[0]])]
    tr = [ "Total", sum(r[1] for r in rows), sum(r[2] for r in rows), (Decimal(sum(r[2] for r in rows)) * 100 / sum(r[1] for r in rows)).quantize(Decimal("0.1")) if rows and sum(r[1] for r in rows) else ZERO, None]
    return result(cols, rows, tr)
