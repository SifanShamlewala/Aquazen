from datetime import timedelta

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


def home(request):
    if request.user.is_authenticated:
        from accounts.views import role_home
        return redirect(role_home(request.user))
    return redirect("accounts:login")  # public website pages are built in Day 2


@owner_required
def admin_dashboard(request):
    since = timezone.now() - timedelta(days=1)
    stats = [
        ("Total Users", User.objects.count(), "people", "primary"),
        ("Technicians", User.objects.filter(role__code="technician").count(), "person-gear", "info"),
        ("Active Technicians", User.objects.filter(role__code="technician", is_active=True).count(), "person-check", "success"),
        ("Registered Customers", User.objects.filter(role__code="customer").count(), "person-heart", "primary"),
        ("Inactive Users", User.objects.filter(is_active=False).count(), "person-x", "danger"),
        ("Failed Emails (pending retry)", EmailDeliveryLog.objects.filter(status="failed").count(), "envelope-exclamation", "warning"),
        ("Audit Events (24h)", AuditLog.objects.filter(timestamp__gte=since).count(), "shield-lock", "secondary"),
        ("Unread Notifications", Notification.objects.filter(user=request.user, is_read=False).count(), "bell", "info"),
    ]
    ctx = {"stats": stats, "recent_logs": AuditLog.objects.all()[:8],
           "recent_notifications": Notification.objects.filter(user=request.user)[:6],
           "quick_actions": [("Add User / Technician", "accounts:user_create", "person-plus"), ("Manage Users", "accounts:user_list", "people"),
                             ("Audit Logs", "audit:list", "shield-lock"), ("Business Settings", "core:settings", "gear")]}
    return render(request, "core/admin_dashboard.html", ctx)


@technician_required
def technician_dashboard(request):
    return render(request, "core/technician_dashboard.html", {"notifications": Notification.objects.filter(user=request.user)[:6]})


@customer_required
def customer_dashboard(request):
    return render(request, "core/customer_dashboard.html", {"notifications": Notification.objects.filter(user=request.user)[:6]})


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
        return render(request, "core/settings.html", {"form": p, "errors": errors, "biz": biz})
    form = {k: getattr(biz, k) for k in ("business_name", "tagline", "address", "city", "state", "pincode", "contact_number", "business_email", "gstin",
            "working_hours", "map_embed_url", "service_coverage", "currency", "currency_symbol", "date_format", "invoice_prefix", "default_tax_rate",
            "smtp_host", "smtp_port", "smtp_username", "from_email", "maintenance_reminder_days", "warranty_reminder_days", "upload_max_mb")}
    form["smtp_use_tls"] = "on" if biz.smtp_use_tls else ""
    form["email_enabled"] = "on" if biz.email_enabled else ""
    return render(request, "core/settings.html", {"form": form, "errors": {}, "biz": biz})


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
