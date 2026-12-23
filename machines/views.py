from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from core.parsing import parse_date_field
from customers.models import Customer
from masters.models import ROBrand, ROModel

from . import services as svc
from .models import ROUnit, Warranty


@owner_required
def unit_list(request):
    qs = ROUnit.objects.select_related("customer", "ro_model__brand")
    listing = build_listing(
        request, qs, per_page=12, date_field="purchase_date",
        search_fields=("unit_id", "serial_number", "customer__name", "customer__customer_id", "customer__mobile", "ro_model__name", "ro_model__model_number", "ro_model__brand__name"),
        sort_map={"id": "unit_id", "customer": "customer__name", "model": "ro_model__name", "serial": "serial_number", "status": "status", "purchase": "purchase_date", "install": "installation_date"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": ROUnit.STATUS},
                 {"name": "verify", "label": "Verification", "field": "verification_status", "choices": ROUnit.VERIFY},
                 {"name": "brand", "label": "Brand", "field": "ro_model__brand_id", "choices": [(b.pk, b.name) for b in ROBrand.objects.order_by("name")]},
                 {"name": "customer", "label": "Customer", "field": "customer_id", "choices": [(c.pk, f"{c.customer_id} {c.name}") for c in Customer.objects.order_by("name")]}])
    return render(request, "machines/unit_list.html", {"listing": listing})


def _form_ctx(form, errors, unit=None):
    return {"form": form, "errors": errors, "unit": unit, "customers": Customer.objects.filter(status="active").order_by("name"),
            "models": ROModel.objects.filter(is_active=True).select_related("brand").order_by("brand__name", "name"),
            "technicians": User.objects.filter(role__code="technician", is_active=True).select_related("profile").order_by("profile__full_name"),
            "statuses": [s for s in ROUnit.STATUS if s[0] in ("pending_installation", "active")], "today": timezone.localdate().isoformat()}


@owner_required
def unit_create(request):
    errors, form = {}, {"purchase_date": "", "status": "pending_installation"}
    if request.method == "POST":
        p = form = request.POST
        errors = {}
        customer = Customer.objects.filter(pk=p.get("customer"), status="active").first() if (p.get("customer") or "").isdigit() else None
        model = ROModel.objects.filter(pk=p.get("ro_model"), is_active=True).first() if (p.get("ro_model") or "").isdigit() else None
        if not customer:
            errors["customer"] = "Select an active customer."
        if not model:
            errors["ro_model"] = "Select an RO model."
        serial = svc.norm_serial(p.get("serial_number"))
        if not serial:
            errors["serial_number"] = "Serial number is required."
        elif svc.serial_exists(serial):
            errors["serial_number"] = "This serial number is already registered."
        e = []
        pdate = parse_date_field(p.get("purchase_date"), "Purchase date", e, required=False)
        idate = parse_date_field(p.get("installation_date"), "Installation date", e, required=False)
        ws = parse_date_field(p.get("warranty_start"), "Warranty start", e, allow_future=True, required=False)
        we = parse_date_field(p.get("warranty_end"), "Warranty end", e, allow_future=True, required=False)
        if ws and we and we < ws:
            e.append("Warranty dates: end date cannot be before the start date.")
        if (ws or we) and not (ws and we):
            e.append("Enter both warranty start and end dates, or leave both blank to use the model's standard warranty.")
        if idate and pdate and idate < pdate:
            e.append("Installation date cannot be before the purchase date.")
        status = p.get("status", "pending_installation")
        if status not in ("pending_installation", "active"):
            e.append("Choose a valid status.")
        if status == "active" and not idate:
            e.append("An active machine needs an installation date.")
        tech = None
        if p.get("technician"):
            tech = User.objects.filter(pk=p["technician"], role__code="technician", is_active=True).first()
            if not tech:
                e.append("Select an active technician.")
        address = v.clean_str(p.get("installation_address")) or (customer.full_address if customer else "")
        if e:
            errors["general"] = e
        if not errors:
            try:
                unit = svc.register_unit(customer=customer, ro_model=model, serial_number=serial, installation_address=address, purchase_date=pdate, installation_date=idate,
                                         status=status, technician=tech, notes=v.clean_str(p.get("machine_notes")), source="manual", warranty_start=ws, warranty_end=we, user=request.user)
                messages.success(request, f"Machine {unit.unit_id} registered.")
                return redirect("machines:unit_detail", pk=unit.pk)
            except svc.MachineError as ex:
                errors["general"] = [str(ex)]
    return render(request, "machines/unit_form.html", _form_ctx(form, errors))


@owner_required
def unit_detail(request, pk):
    u = get_object_or_404(ROUnit.objects.select_related("customer", "ro_model__brand", "installation_technician__profile", "purchase_invoice", "product"), pk=pk)
    from billing.models import Invoice
    from maintenance.models import ComponentType
    unit_invoices = ([u.purchase_invoice] if u.purchase_invoice_id else []) + list(u.invoices.exclude(status="cancelled"))
    ctx = {"u": u, "unit_invoices": unit_invoices, "components": u.components.select_related("component_type", "last_technician__profile"), "component_types": ComponentType.objects.filter(is_active=True), "replacements": u.replacements.select_related("component_type", "technician__profile")[:8], "requests": u.service_requests.all()[:8], "jobs": u.service_jobs.select_related("technician__profile").all()[:8], "warranties": u.warranties.all(), "history": u.history.select_related("changed_by"), "statuses": ROUnit.STATUS, "today": timezone.localdate().isoformat(),
           "customers": Customer.objects.filter(status="active").exclude(pk=u.customer_id).order_by("name")}
    return render(request, "machines/unit_detail.html", ctx)


@owner_required
def unit_edit(request, pk):
    u = get_object_or_404(ROUnit, pk=pk)
    errors = {}
    if request.method == "POST":
        p = request.POST
        e = []
        address = v.clean_str(p.get("installation_address"))
        if not address:
            errors["installation_address"] = "Installation address is required."
        idate = parse_date_field(p.get("installation_date"), "Installation date", e, required=False)
        pdate = parse_date_field(p.get("purchase_date"), "Purchase date", e, required=False)
        tech = None
        if p.get("technician"):
            tech = User.objects.filter(pk=p["technician"], role__code="technician", is_active=True).first()
            if not tech:
                e.append("Select an active technician.")
        if e:
            errors["general"] = e
        if not errors:
            from audit import services as audit
            before = {"installation_address": u.installation_address, "installation_date": str(u.installation_date), "machine_notes": u.machine_notes}
            u.installation_address, u.installation_date, u.purchase_date, u.installation_technician = address, idate, pdate, tech
            u.machine_notes = v.clean_str(p.get("machine_notes"))
            u.save()
            audit.log("machines", "unit_updated", request=request, record_ref=u.unit_id, previous=before,
                      updated={"installation_address": u.installation_address, "installation_date": str(u.installation_date), "machine_notes": u.machine_notes})
            messages.success(request, "Machine updated.")
            return redirect("machines:unit_detail", pk=u.pk)
        form = p
    else:
        form = {"installation_address": u.installation_address, "installation_date": u.installation_date.isoformat() if u.installation_date else "",
                "purchase_date": u.purchase_date.isoformat() if u.purchase_date else "", "technician": u.installation_technician_id or "", "machine_notes": u.machine_notes}
    return render(request, "machines/unit_form.html", {**_form_ctx(form, errors, u), "editing": True})


@owner_required
@require_POST
def unit_status(request, pk):
    e = []
    idate = parse_date_field(request.POST.get("installation_date"), "Installation date", e, required=False)
    try:
        if e:
            raise svc.MachineError(e[0])
        svc.change_status(pk, request.POST.get("status", ""), reason=v.clean_str(request.POST.get("reason")), user=request.user, installation_date=idate)
        messages.success(request, "Machine status updated.")
    except svc.MachineError as ex:
        messages.error(request, str(ex))
    return redirect("machines:unit_detail", pk=pk)


@owner_required
@require_POST
def unit_transfer(request, pk):
    c = Customer.objects.filter(pk=request.POST.get("customer")).first() if (request.POST.get("customer") or "").isdigit() else None
    try:
        if not c:
            raise svc.MachineError("Select the new owner.")
        svc.transfer_unit(pk, c, reason=v.clean_str(request.POST.get("reason")), user=request.user)
        messages.success(request, f"Machine transferred to {c.name}.")
    except svc.MachineError as ex:
        messages.error(request, str(ex))
    return redirect("machines:unit_detail", pk=pk)


@owner_required
@require_POST
def unit_verify(request, pk):
    try:
        svc.verify_unit(pk, request.POST.get("decision") == "approve", user=request.user, note=v.clean_str(request.POST.get("note")))
        messages.success(request, "Verification recorded.")
    except svc.MachineError as ex:
        messages.error(request, str(ex))
    return redirect("machines:unit_detail", pk=pk)
