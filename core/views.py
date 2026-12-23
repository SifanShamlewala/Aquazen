from datetime import timedelta

from django.db.models import Sum

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit import services as audit
from audit.models import AuditLog
from accounts.models import User
from notifications.models import EmailDeliveryLog, Notification
from notifications.services import send_email

from . import validators as v
from .decorators import customer_required, owner_required, technician_required
from .models import BusinessProfile


@owner_required
def admin_dashboard(request):
    from django.db.models import DecimalField, ExpressionWrapper, F, Sum
    from customers.models import Customer
    from masters.models import Product
    from billing.models import Invoice
    from machines.models import ROUnit
    from sales.models import Sale
    from service.models import ServiceJob, ServiceRequest
    from billing.models import Payment
    from machines.models import Warranty
    from maintenance.models import MaintenanceSchedule
    today = timezone.localdate()
    soon = today + timedelta(days=30)
    from .models import ContactEnquiry
    open_inv = Invoice.objects.filter(status__in=["issued", "partially_paid", "overdue"])
    outstanding = sum((i.outstanding for i in open_inv), 0)
    since = timezone.now() - timedelta(days=1)
    prods = Product.objects.filter(is_active=True)
    inv_value = prods.aggregate(t=Sum(ExpressionWrapper(F("current_stock") * F("purchase_price"), output_field=DecimalField(max_digits=18, decimal_places=2))))["t"] or 0
    from inventory.services import low_stock_products
    low = low_stock_products()  # available (physical - reserved) <= minimum
    stats = [
        ("Total Customers", Customer.objects.count(), "people", "primary"),
        ("Total Technicians", User.objects.filter(role__code="technician").count(), "person-gear", "info"),
        ("Total Products", prods.filter(product_type="complete_unit").count(), "box-seam", "primary"),
        ("Total Spare Parts", prods.exclude(product_type="complete_unit").count(), "gear-wide-connected", "info"),
        ("Total Inventory Value", f"₹{inv_value:,.2f}", "currency-rupee", "success"),
        ("Low Stock Items", low.count(), "exclamation-triangle", "warning"),
        ("Registered RO Units", ROUnit.objects.count(), "droplet-half", "primary"),
        ("Active RO Units", ROUnit.objects.filter(status="active").count(), "droplet-fill", "success"),
        ("Total Sales", Sale.objects.filter(status="confirmed").count(), "bag-check", "primary"),
        ("Total Sales Revenue", f"₹{Invoice.objects.filter(invoice_type='sale').exclude(status__in=['draft','cancelled']).aggregate(t=Sum('grand_total'))['t'] or 0:,.2f}", "graph-up-arrow", "success"),
        ("Pending Payments", Invoice.objects.filter(status__in=["issued", "partially_paid", "overdue"]).count(), "hourglass-split", "warning"),
        ("Total Outstanding", f"₹{outstanding:,.2f}", "exclamation-circle", "danger"),
        ("Total Service Requests", ServiceRequest.objects.count(), "inbox", "primary"),
        ("Pending Service Requests", ServiceRequest.objects.filter(status__in=["new", "under_review", "approved"]).count(), "hourglass-split", "warning"),
        ("Active Repair Jobs", ServiceJob.objects.filter(job_type="repair", status__in=ServiceJob.ACTIVE).count(), "wrench-adjustable", "info"),
        ("Completed Service Jobs", ServiceJob.objects.filter(status="completed").count(), "check2-circle", "success"),
        ("Upcoming Filter Replacements", MaintenanceSchedule.objects.filter(status="scheduled", due_date__lte=soon, ro_unit__status__in=["active", "under_maintenance"]).count(), "calendar-check", "info"),
        ("Expiring Warranties", Warranty.objects.filter(is_voided=False, end_date__gte=today, end_date__lte=soon).count(), "shield-exclamation", "warning"),
        ("Open Enquiries", ContactEnquiry.objects.filter(is_handled=False).count(), "chat-left-text", "secondary"),
        ("Failed Emails (pending retry)", EmailDeliveryLog.objects.filter(status="failed").count(), "envelope-exclamation", "danger"),
    ]
    from reports.charts import dashboard_charts, default_range
    d_from, d_to = default_range()
    if v.parse_date(request.GET.get("date_from", "")):
        d_from = v.parse_date(request.GET["date_from"])
    if v.parse_date(request.GET.get("date_to", "")):
        d_to = v.parse_date(request.GET["date_to"])
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    ctx = {"charts": dashboard_charts(d_from, d_to), "d_from": d_from, "d_to": d_to, "stats": stats, "recent_logs": AuditLog.objects.all()[:8], "low_stock": low.select_related("unit").order_by("current_stock")[:8],
           "recent_notifications": Notification.objects.filter(user=request.user)[:6], "recent_sales": Sale.objects.select_related("customer", "invoice")[:6],
           "recent_requests": ServiceRequest.objects.select_related("customer")[:6], "recent_completed": ServiceJob.objects.filter(status="completed").select_related("customer", "technician__profile").order_by("-completed_at")[:6],
           "upcoming_maint": MaintenanceSchedule.objects.filter(status="scheduled", ro_unit__status__in=["active", "under_maintenance"]).select_related("ro_unit__customer", "component_type").order_by("due_date")[:6],
           "expiring_warranties": Warranty.objects.filter(is_voided=False, end_date__gte=today, end_date__lte=today + timedelta(days=60)).select_related("customer", "ro_unit").order_by("end_date")[:6],
           "recent_payments": Payment.objects.select_related("customer", "invoice")[:6], "pending_assign": ServiceRequest.objects.filter(status__in=["approved", "waiting_customer"]).exclude(jobs__status__in=ServiceJob.ACTIVE).select_related("customer").distinct()[:6],
           "quick_actions": [("New Sale", "sales:sale_create", "bag-plus"), ("New Purchase", "inventory:purchase_create", "cart-plus"), ("Add Customer", "customers:customer_create", "person-plus"), ("Add Product", "masters:product_create", "box-seam"),
                             ("Add Technician", "accounts:technician_list", "person-gear"), ("Manage Services", "masters:service_list", "tools"),
                             ("Audit Logs", "audit:list", "shield-lock"), ("Business Settings", "core:settings", "gear")]}
    return render(request, "core/admin_dashboard.html", ctx)


@owner_required
def search(request):
    from .search import global_search
    q = request.GET.get("q", "").strip()
    return render(request, "core/search.html", {"q": q, "groups": global_search(q), "too_short": bool(q) and len(q) < 2})


@technician_required
def technician_dashboard(request):
    from service.models import ServiceJob
    jobs = ServiceJob.objects.filter(technician=request.user)
    today = timezone.localdate()
    stats = [("Total Assigned Jobs", jobs.count(), "briefcase", "primary"), ("Today's Jobs", jobs.filter(scheduled_date=today, status__in=ServiceJob.ACTIVE).count(), "calendar-day", "info"),
             ("Pending Jobs", jobs.filter(status__in=["assigned", "accepted"]).count(), "hourglass-split", "warning"), ("In-Progress Jobs", jobs.filter(status__in=["in_progress", "on_hold", "waiting_spare_parts", "waiting_customer", "rejected_for_rework", "submitted_for_review"]).count(), "wrench-adjustable", "info"),
             ("Completed Jobs", jobs.filter(status="completed").count(), "check2-circle", "success"), ("Rescheduled Jobs", jobs.filter(reschedule_count__gt=0).count(), "calendar2-week", "secondary"),
             ("Cancelled Jobs", jobs.filter(status="cancelled").count(), "x-circle", "danger")]
    upcoming = jobs.filter(status__in=ServiceJob.ACTIVE).select_related("customer").order_by("scheduled_date", "scheduled_time")[:6]
    return render(request, "core/technician_dashboard.html", {"notifications": Notification.objects.filter(user=request.user)[:6], "stats": stats, "upcoming": upcoming})


@customer_required
def customer_dashboard(request):
    from portal.views import dashboard_data, me
    ctx = dashboard_data(me(request))
    ctx["notifications"] = Notification.objects.filter(user=request.user)[:6]
    return render(request, "core/customer_dashboard.html", ctx)


@owner_required
def business_settings(request):
    biz = BusinessProfile.get()
    errors = {}
    if request.method == "POST":
        p = request.POST
        text_fields = ("business_name", "tagline", "address", "city", "state", "pincode", "contact_number", "business_email", "gstin",
                       "working_hours", "map_embed_url", "service_coverage", "currency", "currency_symbol", "date_format", "invoice_prefix",
                       "smtp_host", "smtp_username", "from_email", "maintenance_reminder_days", "warranty_reminder_days")
        f = {k: v.clean_str(p.get(k)) for k in text_fields}
        errors["business_name"] = v.required_error(f["business_name"], "Business name")
        errors["business_email"] = v.email_error(f["business_email"], required=False)
        errors["from_email"] = v.email_error(f["from_email"], required=False)
        errors["contact_number"] = "" if not f["contact_number"] or f["contact_number"].replace("+", "").replace("-", "").replace(" ", "").isdigit() else "Enter a valid contact number."
        errors["pincode"] = v.pincode_error(f["pincode"], required=False)
        try:
            tax = float(p.get("default_tax_rate") or 0)
            if not 0 <= tax <= 100:
                raise ValueError
        except ValueError:
            errors["default_tax_rate"] = "Tax rate must be between 0 and 100."
        try:
            port = int(p.get("smtp_port") or 587)
            mb = int(p.get("upload_max_mb") or 5)
            if not (1 <= port <= 65535): raise ValueError
            if not (1 <= mb <= 25): errors["upload_max_mb"] = "Upload limit must be 1-25 MB."
        except ValueError:
            errors["smtp_port"] = "Enter a valid port."
        for k in ("maintenance_reminder_days", "warranty_reminder_days"):
            if not BusinessProfile.parse_days(f[k]):
                errors[k] = "Enter comma-separated day numbers, e.g. 30,15,7,0."
        logo = request.FILES.get("logo")
        if f["map_embed_url"] and not f["map_embed_url"].startswith("https://"):
            errors["map_embed_url"] = "Map URL must start with https://"
        if logo and (e := v.upload_error(logo, biz.upload_max_mb, {".jpg", ".jpeg", ".png", ".webp"}, {"image/jpeg", "image/png", "image/webp"})):
            errors["logo"] = e
        errors = {k: e for k, e in errors.items() if e}
        if not errors:
            before = {"business_name": biz.business_name, "smtp_host": biz.smtp_host, "invoice_prefix": biz.invoice_prefix}
            for k, val in f.items():
                setattr(biz, k, val)
            biz.default_tax_rate, biz.smtp_port, biz.upload_max_mb = tax, port, mb
            biz.smtp_use_tls = p.get("smtp_use_tls") == "on"
            biz.email_enabled = p.get("email_enabled") == "on"
            if p.get("smtp_password"):
                biz.set_smtp_password(p["smtp_password"])
            if logo:
                biz.logo = logo
            biz.save()
            audit.log("settings", "business_settings_updated", request=request, record_ref="BusinessProfile", previous=before,
                      updated={"business_name": biz.business_name, "smtp_host": biz.smtp_host, "invoice_prefix": biz.invoice_prefix})
            messages.success(request, "Business settings saved.")
            return redirect("core:settings")
        return render(request, "core/settings.html", {"form": p, "errors": errors, "biz": biz, "numbering": _numbering_rows(biz)})
    form = {k: getattr(biz, k) for k in ("business_name", "tagline", "address", "city", "state", "pincode", "contact_number", "business_email", "gstin",
            "working_hours", "map_embed_url", "service_coverage", "currency", "currency_symbol", "date_format", "invoice_prefix", "default_tax_rate",
            "smtp_host", "smtp_port", "smtp_username", "from_email", "maintenance_reminder_days", "warranty_reminder_days", "upload_max_mb")}
    form["smtp_use_tls"] = "on" if biz.smtp_use_tls else ""
    form["email_enabled"] = "on" if biz.email_enabled else ""
    return render(request, "core/settings.html", {"form": form, "errors": {}, "biz": biz, "numbering": _numbering_rows(biz)})


def _numbering_rows(biz):
    from .models import NumberSequence
    from .numbering import FORMATS
    year = timezone.localdate().year
    rows = []
    for key, (prefix, yearly) in FORMATS.items():
        prefix = biz.invoice_prefix or prefix if key == "invoice" else prefix
        seq = NumberSequence.objects.filter(key=key, year=year if yearly else 0).first()
        last = seq.last_value if seq else 0
        rows.append((key.replace("_", " ").title(), f"{prefix}-{year}-0001" if yearly else f"{prefix}-0001", last))
    return rows


@owner_required
@require_POST
def test_email(request):
    entry = send_email(request.user.email, "Aquazen test email", "This is a test email from Aquazen Business Settings.")
    if entry.status == "sent":
        messages.success(request, f"Test email sent to {request.user.email}.")
    else:
        messages.error(request, f"Test email failed: {entry.last_error or entry.status}")
    return redirect("core:settings")


# ---- error pages
def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
