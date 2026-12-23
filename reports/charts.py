"""Dashboard chart data - every series is computed from live records (PDF §6.2)."""
from collections import Counter, OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone


def month_keys(d_from, d_to):
    keys, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month) and len(keys) < 36:
        keys.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return keys


def default_range():
    t = timezone.localdate()
    y, m = t.year, t.month - 5
    if m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1), t


def f(x):
    return float(x or 0)


def dashboard_charts(d_from, d_to):
    from billing.models import Invoice, Payment
    from customers.models import Customer
    from inventory.models import StockTransaction
    from masters.models import Product
    from sales.models import SaleItem
    from service.models import ServiceJob, ServiceRequest
    months = month_keys(d_from, d_to)
    zero = lambda: OrderedDict((k, Decimal(0)) for k in months)
    sales, service, pays, cust = zero(), zero(), zero(), OrderedDict((k, 0) for k in months)
    for i in Invoice.objects.exclude(status__in=["draft", "cancelled"]).filter(invoice_date__gte=d_from, invoice_date__lte=d_to):
        (sales if i.invoice_type == "sale" else service)[i.invoice_date.strftime("%Y-%m")] += i.grand_total
    for p in Payment.objects.filter(status="success", payment_date__gte=d_from, payment_date__lte=d_to):
        pays[p.payment_date.strftime("%Y-%m")] += p.amount
    for c in Customer.objects.filter(registration_date__gte=d_from, registration_date__lte=d_to):
        cust[c.registration_date.strftime("%Y-%m")] += 1
    req = Counter(ServiceRequest.objects.filter(request_date__date__gte=d_from, request_date__date__lte=d_to).values_list("status", flat=True))
    status_labels = dict(ServiceRequest.STATUS)
    jobs = Counter()
    for t in ServiceJob.objects.filter(scheduled_date__gte=d_from, scheduled_date__lte=d_to).exclude(status="cancelled").values_list("job_type", flat=True):
        jobs["Installation" if t == "installation" else "Repair" if t == "repair" else "Maintenance"] += 1
    top = (SaleItem.objects.filter(sale__status="confirmed", sale__sale_date__gte=d_from, sale__sale_date__lte=d_to).values("product__name").annotate(q=Sum("quantity")).order_by("-q")[:8])
    consumed = (StockTransaction.objects.filter(txn_type__in=StockTransaction.CONSUMPTION, txn_date__date__gte=d_from, txn_date__date__lte=d_to).values("product__name").annotate(q=Sum("qty_out")).order_by("-q")[:8])
    tech = defaultdict(lambda: [0, 0])
    for j in ServiceJob.objects.filter(scheduled_date__gte=d_from, scheduled_date__lte=d_to).exclude(status="cancelled").select_related("technician__profile"):
        t = tech[j.technician.profile.full_name]; t[0] += 1; t[1] += j.status == "completed"
    stock = (Product.objects.filter(is_active=True).values("category__name").annotate(q=Sum("current_stock")).order_by("category__name"))
    lbl = [datetime_label(k) for k in months]
    return [
        {"id": "c_sales", "title": "Monthly Sales Revenue (₹)", "type": "bar", "labels": lbl, "sets": [{"label": "Sales", "data": [f(v) for v in sales.values()]}]},
        {"id": "c_service", "title": "Monthly Service Revenue (₹)", "type": "bar", "labels": lbl, "sets": [{"label": "Service", "data": [f(v) for v in service.values()]}]},
        {"id": "c_cust", "title": "New Customer Registrations", "type": "line", "labels": lbl, "sets": [{"label": "Customers", "data": list(cust.values())}]},
        {"id": "c_req", "title": "Service Requests by Status", "type": "doughnut", "labels": [status_labels[k] for k in req], "sets": [{"label": "Requests", "data": list(req.values())}]},
        {"id": "c_jobs", "title": "Installation vs Repair vs Maintenance Jobs", "type": "pie", "labels": list(jobs.keys()), "sets": [{"label": "Jobs", "data": list(jobs.values())}]},
        {"id": "c_top", "title": "Top-Selling RO Products", "type": "bar", "labels": [t["product__name"] for t in top], "sets": [{"label": "Units sold", "data": [f(t["q"]) for t in top]}]},
        {"id": "c_parts", "title": "Most Consumed Spare Parts", "type": "bar", "labels": [t["product__name"] for t in consumed], "sets": [{"label": "Quantity", "data": [f(t["q"]) for t in consumed]}]},
        {"id": "c_tech", "title": "Technician Job Performance", "type": "bar", "labels": list(tech.keys()), "sets": [{"label": "Assigned", "data": [v[0] for v in tech.values()]}, {"label": "Completed", "data": [v[1] for v in tech.values()]}]},
        {"id": "c_pay", "title": "Monthly Payment Collection (₹)", "type": "line", "labels": lbl, "sets": [{"label": "Collected", "data": [f(v) for v in pays.values()]}]},
        {"id": "c_stock", "title": "Inventory Stock Overview (units by category)", "type": "bar", "labels": [s["category__name"] for s in stock], "sets": [{"label": "Units in stock", "data": [f(s["q"]) for s in stock]}]},
    ]


def datetime_label(key):
    y, m = key.split("-")
    return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(m) - 1] + f" {y[2:]}"
