"""Customer self-service portal (PDF §19). Every query is scoped to the logged-in customer's own record."""
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from billing.models import Invoice, Payment
from core import validators as v
from core.decorators import customer_required
from core.listing import build_listing
from core.parsing import parse_date_field
from customers.services import customer_for_user
from machines import services as machines
from machines.models import ROUnit, Warranty
from maintenance.models import MaintenanceSchedule
from masters.models import ROModel
from notifications.services import notify_owners
from sales.models import Sale
from service import services as svc
from service.models import PRIORITIES, PROBLEM_CATEGORIES, REQUEST_TYPES, ServiceJob, ServiceRequest

OPEN_REQUEST = ("new", "under_review", "approved", "assigned", "in_progress", "waiting_customer", "waiting_spare_parts")
OPEN_INVOICE = ("issued", "partially_paid", "overdue")


def me(request):
    c = customer_for_user(request.user)
    if c is None:
        raise Http404
    return c


def dashboard_data(c):
    today = timezone.localdate()
    units = ROUnit.objects.filter(customer=c)
    verified = units.filter(verification_status="verified")
    sched = MaintenanceSchedule.objects.filter(ro_unit__customer=c, status="scheduled", ro_unit__status__in=["active", "under_maintenance"])
    warranties = Warranty.objects.filter(customer=c, is_voided=False)
    open_inv = Invoice.objects.filter(customer=c, status__in=OPEN_INVOICE)
    outstanding = sum((i.outstanding for i in open_inv), 0)
    stats = [("Registered RO Units", units.count(), "droplet-half", "primary"), ("Active Machines", units.filter(status="active").count(), "droplet-fill", "success"),
             ("Active Warranties", sum(1 for w in warranties if w.status in ("active", "expiring_soon")), "shield-check", "info"),
             ("Upcoming Maintenance", sched.filter(due_date__lte=today + timedelta(days=30)).count(), "calendar-check", "warning"),
             ("Pending Service Requests", ServiceRequest.objects.filter(customer=c, status__in=OPEN_REQUEST).count(), "inbox", "secondary"),
             ("Completed Services", ServiceJob.objects.filter(customer=c, status="completed").count(), "check2-circle", "success"),
             ("Outstanding Bills", f"₹{outstanding:,.2f}", "exclamation-circle", "danger")]
    return {"stats": stats, "units": verified.select_related("ro_model__brand")[:5], "upcoming": sched.select_related("ro_unit", "component_type").order_by("due_date")[:5],
            "expiring": [w for w in warranties.select_related("ro_unit").order_by("end_date") if w.end_date and w.status in ("expiring_soon", "expired") and w.days_left is not None and w.days_left >= -30][:5],
            "requests": ServiceRequest.objects.filter(customer=c).select_related("ro_unit")[:5],
            "history": ServiceJob.objects.filter(customer=c, status="completed").select_related("technician__profile", "ro_unit").order_by("-completed_at")[:5],
            "purchases": Sale.objects.filter(customer=c, status="confirmed").select_related("invoice")[:5], "pending_invoices": open_inv.order_by("due_date")[:5],
            "payments": Payment.objects.filter(customer=c).select_related("invoice")[:5], "today": today}


# ------------------------------------------------------------------ machines
@customer_required
def units(request):
    c = me(request)
    listing = build_listing(request, ROUnit.objects.filter(customer=c).select_related("ro_model__brand"), search_fields=("unit_id", "serial_number", "ro_model__name", "ro_model__brand__name"),
                            sort_map={"id": "unit_id", "model": "ro_model__name", "status": "status", "install": "installation_date"}, default_sort="-pk",
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": ROUnit.STATUS}])
    return render(request, "portal/units.html", {"listing": listing})


@customer_required
def unit_detail(request, pk):
    c = me(request)
    u = get_object_or_404(ROUnit.objects.select_related("ro_model__brand", "installation_technician__profile"), pk=pk, customer=c)
    ctx = {"u": u, "warranties": u.warranties.all(), "components": u.components.select_related("component_type"), "schedules": u.maintenance_schedules.filter(status="scheduled").select_related("component_type"),
           "replacements": u.replacements.select_related("component_type")[:10], "jobs": u.service_jobs.filter(status="completed").select_related("technician__profile").order_by("-completed_at")[:10],
           "requests": u.service_requests.all()[:5]}
    return render(request, "portal/unit_detail.html", ctx)


@customer_required
def unit_register(request):
    c = me(request)
    errors, form = [], {}
    if request.method == "POST":
        p = form = request.POST
        model = ROModel.objects.filter(pk=p.get("ro_model"), is_active=True).first() if (p.get("ro_model") or "").isdigit() else None
        if not model:
            errors.append("Select your purifier model.")
        serial = machines.norm_serial(p.get("serial_number"))
        if not serial:
            errors.append("Enter the serial number printed on the machine.")
        elif machines.serial_exists(serial):
            errors.append("This serial number is already registered. If it is yours, please contact us.")
        pdate = parse_date_field(p.get("purchase_date"), "Purchase date", errors, required=False)
        idate = parse_date_field(p.get("installation_date"), "Installation date", errors, required=False)
        if idate and pdate and idate < pdate:
            errors.append("Installation date cannot be before the purchase date.")
        address = v.clean_str(p.get("installation_address")) or c.full_address
        if not errors:
            try:
                unit = machines.register_unit(customer=c, ro_model=model, serial_number=serial, installation_address=address, purchase_date=pdate, installation_date=idate,
                                              status="pending_installation", notes=v.clean_str(p.get("machine_notes")), source="customer", verification="pending", start_warranty_now=False, user=request.user)
                notify_owners("RO unit registration request", f"{c.name} registered {model.name} (S/N {serial}) – awaiting your verification.", notif_type="machine", module="machines",
                              record_id=unit.pk, record_ref=unit.unit_id, email=False, dedupe_key=f"unit_request:{unit.pk}")
                messages.success(request, f"Your machine {unit.unit_id} was submitted. We will verify it shortly; you can book services once it is verified.")
                return redirect("portal:unit_detail", pk=unit.pk)
            except machines.MachineError as e:
                errors.append(str(e))
    return render(request, "portal/unit_register.html", {"form": form, "errors": errors, "models": ROModel.objects.filter(is_active=True).select_related("brand").order_by("brand__name", "name"), "today": timezone.localdate().isoformat()})


@customer_required
def maintenance(request):
    c = me(request)
    qs = MaintenanceSchedule.objects.filter(ro_unit__customer=c, status="scheduled").select_related("ro_unit", "component_type")
    listing = build_listing(request, qs, default_sort="due_date", search_fields=("ro_unit__unit_id", "component_type__name"), sort_map={"due": "due_date", "unit": "ro_unit__unit_id", "component": "component_type__name"},
                            date_field="due_date")
    return render(request, "portal/maintenance.html", {"listing": listing, "today": timezone.localdate()})


@customer_required
def warranties(request):
    c = me(request)
    listing = build_listing(request, Warranty.objects.filter(customer=c).select_related("ro_unit"), search_fields=("warranty_number", "serial_number", "ro_unit__unit_id"), default_sort="end_date",
                            sort_map={"number": "warranty_number", "end": "end_date", "start": "start_date"}, filters=[{"name": "type", "label": "Type", "field": "warranty_type", "choices": Warranty.TYPES}])
    return render(request, "portal/warranties.html", {"listing": listing})


# ------------------------------------------------------------------ service requests
@customer_required
def book_service(request):
    c = me(request)
    bookable = ROUnit.objects.filter(customer=c, verification_status="verified").exclude(status="deactivated").select_related("ro_model")
    errors, form = [], {"request_type": request.GET.get("type", "repair"), "priority": "normal", "ro_unit": request.GET.get("unit", "")}
    if request.method == "POST":
        p = form = request.POST
        unit = bookable.filter(pk=p.get("ro_unit")).first() if (p.get("ro_unit") or "").isdigit() else None   # only own, verified machines
        if not unit:
            errors.append("Select one of your registered machines.")
        pref = parse_date_field(p.get("preferred_date"), "Preferred visit date", errors, allow_future=True, required=False)
        files = request.FILES.getlist("images")[:3]
        from core.models import BusinessProfile
        errors += [f"{f.name}: {e}" for f in files if (e := v.upload_error(f, BusinessProfile.get().upload_max_mb))]
        if (p.get("priority") or "normal") not in dict(PRIORITIES):
            errors.append("Choose a valid priority.")
        if not errors:
            try:
                req = svc.create_request(customer=c, ro_unit=unit, request_type=p.get("request_type", ""), problem_category=p.get("problem_category", "other"), description=p.get("problem_description", ""),
                                         priority=p.get("priority") or "normal", preferred_date=pref, address=v.clean_str(p.get("service_address")), source="customer", user=request.user)
                for f in files:
                    svc.add_image(file=f, kind="problem", user=request.user, service_request=req)
                svc.notify_request_created(req)
                messages.success(request, f"Your request {req.request_number} has been submitted.")
                return redirect("portal:request_detail", pk=req.pk)
            except svc.ERRORS as e:
                errors.append(str(e))
    return render(request, "portal/book_service.html", {"form": form, "errors": errors, "units": bookable, "types": REQUEST_TYPES, "categories": PROBLEM_CATEGORIES, "priorities": PRIORITIES,
                  "today": timezone.localdate().isoformat()})


@customer_required
def requests_list(request):
    c = me(request)
    listing = build_listing(request, ServiceRequest.objects.filter(customer=c).select_related("ro_unit"), date_field="request_date", date_is_datetime=True,
                            search_fields=("request_number", "ro_unit__unit_id", "problem_description"), sort_map={"number": "request_number", "date": "request_date", "status": "status", "type": "request_type"},
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": ServiceRequest.STATUS}, {"name": "type", "label": "Type", "field": "request_type", "choices": REQUEST_TYPES}])
    return render(request, "portal/requests.html", {"listing": listing})


@customer_required
def request_detail(request, pk):
    c = me(request)
    r = get_object_or_404(ServiceRequest.objects.select_related("ro_unit__ro_model"), pk=pk, customer=c)
    jobs = r.jobs.exclude(status="cancelled").select_related("technician__profile").order_by("-id")
    return render(request, "portal/request_detail.html", {"r": r, "jobs": jobs, "history": r.history.all(), "images": r.images.all(), "can_cancel": r.status in ("new", "under_review"),
                  "reports": [j.report for j in jobs if j.status == "completed" and hasattr(j, "report")], "invoices": [j.invoices.exclude(status="cancelled").first() for j in jobs if j.status == "completed"]})


@customer_required
@require_POST
def request_cancel(request, pk):
    c = me(request)
    r = get_object_or_404(ServiceRequest, pk=pk, customer=c)
    try:
        if r.status not in ("new", "under_review"):
            raise svc.ServiceError("This request is already being processed. Please contact us to cancel it.")
        svc.set_request_status(r.pk, "cancelled", user=request.user, note="Cancelled by customer")
        messages.success(request, f"Request {r.request_number} cancelled.")
    except svc.ERRORS as e:
        messages.error(request, str(e))
    return redirect("portal:request_detail", pk=pk)


@customer_required
def history(request):
    c = me(request)
    qs = ServiceJob.objects.filter(customer=c, status="completed").select_related("technician__profile", "ro_unit").prefetch_related("spare_parts__product", "service_items__service", "invoices")
    listing = build_listing(request, qs, date_field="completed_at", date_is_datetime=True, default_sort="-completed_at", search_fields=("job_number", "ro_unit__unit_id", "work_performed"),
                            sort_map={"date": "completed_at", "number": "job_number", "type": "job_type"}, filters=[{"name": "type", "label": "Type", "field": "job_type", "choices": ServiceJob._meta.get_field("job_type").choices}])
    rows = []
    for j in listing.page_obj:
        inv = next((i for i in j.invoices.all() if i.status != "cancelled"), None)
        rows.append({"j": j, "parts": ", ".join(f"{p.product.name} × {p.quantity:g}" for p in j.spare_parts.all() if p.status == "issued"), "services": ", ".join(s.service.name for s in j.service_items.all()),
                     "inv": inv, "report": getattr(j, "report", None) if hasattr(j, "report") else None})
    return render(request, "portal/history.html", {"listing": listing, "rows": rows})


# ------------------------------------------------------------------ bills
@customer_required
def purchases(request):
    c = me(request)
    listing = build_listing(request, Sale.objects.filter(customer=c, status="confirmed").select_related("invoice"), date_field="sale_date", search_fields=("sale_number", "invoice__invoice_number"),
                            sort_map={"date": "sale_date", "number": "sale_number", "total": "grand_total"}, default_sort="-sale_date")
    return render(request, "portal/purchases.html", {"listing": listing})


@customer_required
def invoices(request):
    c = me(request)
    from billing.services import mark_overdue_invoices
    mark_overdue_invoices()
    qs = Invoice.objects.filter(customer=c).exclude(status__in=["draft", "cancelled"])
    listing = build_listing(request, qs, date_field="invoice_date", search_fields=("invoice_number",), default_sort="-invoice_date",
                            sort_map={"number": "invoice_number", "date": "invoice_date", "total": "grand_total", "status": "status", "due": "due_date"},
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": [(k, t) for k, t in Invoice.STATUS if k not in ("draft", "cancelled")]},
                                     {"name": "type", "label": "Type", "field": "invoice_type", "choices": Invoice.TYPES}])
    return render(request, "portal/invoices.html", {"listing": listing, "outstanding": sum((i.outstanding for i in qs.filter(status__in=OPEN_INVOICE)), 0)})


@customer_required
def invoice_detail(request, pk):
    c = me(request)
    inv = get_object_or_404(Invoice.objects.exclude(status__in=["draft", "cancelled"]), pk=pk, customer=c)
    return render(request, "portal/invoice_detail.html", {"inv": inv, "items": inv.items.all(), "payments": inv.payments.all(), "can_pay": inv.status in OPEN_INVOICE, "credit_notes": inv.credit_notes.all()})


@customer_required
def payments(request):
    c = me(request)
    listing = build_listing(request, Payment.objects.filter(customer=c).select_related("invoice"), date_field="payment_date", search_fields=("payment_number", "invoice__invoice_number", "transaction_reference"),
                            sort_map={"date": "payment_date", "number": "payment_number", "amount": "amount", "status": "status"}, default_sort="-id",
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": Payment.STATUS}])
    return render(request, "portal/payments.html", {"listing": listing, "paid_total": Payment.objects.filter(customer=c, status="success").aggregate(t=Sum("amount"))["t"] or 0})
