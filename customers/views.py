from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Role, User
from accounts.services import create_user
from audit import services as audit
from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from notifications.models import Notification
from notifications.services import notify

from . import services
from .models import Customer


def _fields(p):
    f = {k: v.clean_str(p.get(k)) for k in ("name", "mobile", "email", "alternate_contact", "address", "city", "state", "pincode", "remarks")}
    f["email"] = f["email"].lower()
    return f


def _validate(f, instance=None):
    e = {"name": v.required_error(f["name"], "Customer name"), "mobile": v.mobile_error(f["mobile"]), "email": v.email_error(f["email"], required=False),
         "alternate_contact": v.mobile_error(f["alternate_contact"], required=False), "address": v.required_error(f["address"], "Address"),
         "city": v.required_error(f["city"], "City"), "state": v.required_error(f["state"], "State"), "pincode": v.pincode_error(f["pincode"])}
    e = {k: x for k, x in e.items() if x}
    for k, msg in services.duplicate_errors(f["mobile"] if "mobile" not in e else None, f["email"] if "email" not in e else None, instance.pk if instance else None).items():
        e[k] = msg
    if instance and instance.user_id:  # linked login must stay unique too
        uq = User.objects.exclude(pk=instance.user_id)
        if "email" not in e and f["email"] and uq.filter(email__iexact=f["email"]).exists():
            e["email"] = "This email is used by another login."
        if "mobile" not in e and uq.filter(mobile=f["mobile"]).exists():
            e["mobile"] = "This mobile is used by another login."
    return e


@owner_required
def customer_list(request):
    qs = Customer.objects.select_related("user")
    listing = build_listing(
        request, qs, search_fields=("name", "customer_id", "mobile", "email", "address", "city", "alternate_contact"),
        sort_map={"id": "customer_id", "name": "name", "mobile": "mobile", "city": "city", "date": "registration_date", "status": "status"},
        default_sort="-pk", date_field="registration_date",
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": Customer.STATUS},
                 {"name": "login", "label": "Portal login", "field": "user__isnull", "cast": lambda x: x == "0", "choices": [("1", "Has login"), ("0", "No login")]}])
    return render(request, "customers/list.html", {"listing": listing})


@owner_required
def customer_create(request):
    errors, form = {}, {}
    if request.method == "POST":
        p = request.POST
        form, f = p, _fields(p)
        errors = _validate(f)
        make_login = p.get("create_login") == "on"
        if make_login:
            if not f["email"]:
                errors.setdefault("email", "Email is required to create a portal login.")
            pw = v.password_errors(p.get("password"), p.get("confirm_password"))
            if pw:
                errors["password"] = " ".join(pw)
            if f["email"] and User.objects.filter(email__iexact=f["email"]).exists():
                errors["email"] = "This email is already used by a login."
            if User.objects.filter(mobile=f["mobile"]).exists():
                errors["mobile"] = "This mobile is already used by a login."
        if not errors:
            with transaction.atomic():
                user = None
                if make_login:
                    user = create_user(username=f["email"], email=f["email"], password=p["password"], role_code=Role.CUSTOMER, full_name=f["name"],
                                       mobile=f["mobile"], address=f["address"], city=f["city"], state=f["state"], pincode=f["pincode"])
                c = services.create_customer(name=f["name"], mobile=f["mobile"], email=f["email"], alternate_contact=f["alternate_contact"], address=f["address"],
                                             city=f["city"], state=f["state"], pincode=f["pincode"], remarks=f["remarks"], user=user)
                audit.log("customers", "customer_created", request=request, record_ref=c.customer_id, updated={"name": c.name, "mobile": c.mobile, "login": bool(user)})
            if user:
                services.sync_from_user(user)
                notify(user, "Welcome to Aquazen", f"Hello {c.name}, your customer account has been created. Sign in with {user.email}.", notif_type="registration",
                       module="customers", record_id=c.pk, record_ref=c.customer_id)
            messages.success(request, f"Customer {c.customer_id} created.")
            return redirect("customers:customer_detail", pk=c.pk)
    return render(request, "customers/form.html", {"form": form, "errors": errors, "creating": True})


@owner_required
def customer_detail(request, pk):
    c = get_object_or_404(Customer.objects.select_related("user"), pk=pk)
    notes = Notification.objects.filter(user=c.user)[:10] if c.user_id else []
    return render(request, "customers/detail.html", {"c": c, "notes": notes, "units": c.ro_units.select_related("ro_model__brand")[:10], "invoices": c.invoices.all()[:10], "requests": c.service_requests.select_related("ro_unit")[:10], "warranties": c.warranties.select_related("ro_unit")[:10],
                  "sales": c.sales.filter(status="confirmed").select_related("invoice")[:10], "schedules": __import__("maintenance.models", fromlist=["MaintenanceSchedule"]).MaintenanceSchedule.objects.filter(ro_unit__customer=c, status="scheduled").select_related("ro_unit", "component_type").order_by("due_date")[:10]})


@owner_required
def customer_edit(request, pk):
    c = get_object_or_404(Customer, pk=pk)
    errors = {}
    if request.method == "POST":
        p = request.POST
        f = _fields(p)
        errors = _validate(f, c)
        if not errors:
            before = {k: getattr(c, k) for k in f}
            with transaction.atomic():
                for k, val in f.items():
                    setattr(c, k, (val or None) if k == "email" else val)
                c.save()
                services.sync_to_user(c)
                audit.log("customers", "customer_updated", request=request, record_ref=c.customer_id,
                          previous={k: x for k, x in before.items() if x != f[k] and not (k == "email" and x is None and not f[k])},
                          updated={k: x for k, x in f.items() if before[k] != x and not (k == "email" and before[k] is None and not x)})
            messages.success(request, "Customer updated.")
            return redirect("customers:customer_detail", pk=c.pk)
        form = p
    else:
        form = {"name": c.name, "mobile": c.mobile, "email": c.email or "", "alternate_contact": c.alternate_contact, "address": c.address,
                "city": c.city, "state": c.state, "pincode": c.pincode, "remarks": c.remarks}
    return render(request, "customers/form.html", {"form": form, "errors": errors, "creating": False, "c": c})


@owner_required
@require_POST
def customer_toggle(request, pk):
    c = get_object_or_404(Customer, pk=pk)
    c.status = "inactive" if c.is_active else "active"
    c.save(update_fields=["status"])
    if c.user_id:
        services.sync_to_user(c)  # login follows customer status
    audit.log("customers", "customer_activated" if c.is_active else "customer_deactivated", request=request, record_ref=c.customer_id)
    messages.success(request, f"Customer {c.customer_id} {'activated' if c.is_active else 'deactivated'}.")
    return redirect(request.POST.get("next") or "customers:customer_list")
