from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from audit import services as audit
from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from core.parsing import parse_date_field, parse_decimal
from customers.models import Customer
from machines.models import ROUnit, Warranty
from masters.models import Product, ROModel

from . import services as svc
from .models import ComponentType, MaintenanceSchedule, ModelComponentInterval, ROUnitComponent

BUCKETS = [("", "All open"), ("overdue", "Overdue"), ("today", "Due today"), ("7", "Within 7 days"), ("15", "8-15 days"), ("30", "16-30 days"), ("future", "Future")]


# ================================================================== component master
@owner_required
def component_list(request):
    listing = build_listing(request, ComponentType.objects.select_related("product"), search_fields=("name", "description", "product__name"), default_sort="name",
                            sort_map={"name": "name", "interval": "standard_interval_days", "status": "is_active"},
                            filters=[{"name": "status", "label": "Status", "field": "is_active", "cast": lambda x: x == "1", "choices": [("1", "Active"), ("0", "Inactive")]}])
    return render(request, "maintenance/component_list.html", {"listing": listing})


def _component_form(request, ct=None):
    errors, form = {}, {}
    models_ = ROModel.objects.filter(is_active=True).select_related("brand").order_by("brand__name", "name")
    if request.method == "POST":
        p = form = request.POST
        name = v.clean_str(p.get("name"))
        if not name:
            errors["name"] = "Component name is required."
        elif ComponentType.objects.filter(name__iexact=name).exclude(pk=ct.pk if ct else None).exists():
            errors["name"] = "A component with this name already exists."
        e = []
        interval = parse_decimal(p.get("standard_interval_days"), "Standard replacement interval", e, positive=True, max_=3650)
        usage = parse_decimal(p.get("recommended_usage_days"), "Recommended usage", e, positive=True, max_=3650) if p.get("recommended_usage_days") else None
        wm = parse_decimal(p.get("warranty_months") or "0", "Warranty months", e, min_=0, max_=120)
        product = Product.objects.filter(pk=p.get("product"), is_active=True).first() if (p.get("product") or "").isdigit() else None
        if p.get("product") and not product:
            e.append("Choose a valid product.")
        if e:
            errors["general"] = e
        if not errors:
            ct = ct or ComponentType()
            before = {"name": ct.name, "interval": ct.standard_interval_days} if ct.pk else None
            ct.name, ct.product, ct.standard_interval_days = name, product, int(interval)
            ct.recommended_usage_days, ct.warranty_months, ct.description = (int(usage) if usage else None), int(wm), v.clean_str(p.get("description"))
            ct.save()
            ct.applicable_models.set(models_.filter(pk__in=[x for x in p.getlist("applicable_models") if x.isdigit()]))
            audit.log("maintenance", "component_saved", request=request, record_ref=ct.name, previous=before, updated={"name": ct.name, "interval": ct.standard_interval_days})
            messages.success(request, "Component saved.")
            return redirect("maintenance:component_detail", pk=ct.pk)
    elif ct:
        form = {"name": ct.name, "product": ct.product_id or "", "standard_interval_days": ct.standard_interval_days, "recommended_usage_days": ct.recommended_usage_days or "",
                "warranty_months": ct.warranty_months, "description": ct.description}
    else:
        form = {"standard_interval_days": 180, "warranty_months": 0}
    selected = [str(x) for x in (request.POST.getlist("applicable_models") if request.method == "POST" else (ct.applicable_models.values_list("pk", flat=True) if ct else []))]
    return render(request, "maintenance/component_form.html", {"form": form, "errors": errors, "ct": ct, "models": models_, "selected": selected,
                  "products": Product.objects.filter(is_active=True).exclude(product_type="complete_unit").order_by("name")})


@owner_required
def component_create(request):
    return _component_form(request)


@owner_required
def component_edit(request, pk):
    return _component_form(request, get_object_or_404(ComponentType, pk=pk))


@owner_required
def component_detail(request, pk):
    ct = get_object_or_404(ComponentType.objects.select_related("product"), pk=pk)
    return render(request, "maintenance/component_detail.html", {"ct": ct, "intervals": ct.model_intervals.select_related("ro_model__brand"), "applicable": ct.applicable_models.select_related("brand"),
                  "models": ROModel.objects.filter(is_active=True).select_related("brand").order_by("brand__name", "name"), "installed": ct.unit_components.filter(status="active").count()})


@owner_required
@require_POST
def component_toggle(request, pk):
    ct = get_object_or_404(ComponentType, pk=pk)
    ct.is_active = not ct.is_active
    ct.save(update_fields=["is_active"])
    audit.log("maintenance", "component_activated" if ct.is_active else "component_deactivated", request=request, record_ref=ct.name)
    messages.success(request, f"{ct.name} {'activated' if ct.is_active else 'deactivated'}.")
    return redirect(request.POST.get("next") or "maintenance:component_list")


@owner_required
@require_POST
def component_interval(request, pk):
    ct = get_object_or_404(ComponentType, pk=pk)
    errs = []
    days = parse_decimal(request.POST.get("interval_days"), "Interval", errs, positive=True, max_=3650)
    model = ROModel.objects.filter(pk=request.POST.get("ro_model")).first() if (request.POST.get("ro_model") or "").isdigit() else None
    if request.POST.get("remove") and model:
        ModelComponentInterval.objects.filter(ro_model=model, component_type=ct).delete()
        audit.log("maintenance", "model_interval_removed", request=request, record_ref=ct.name, remarks=model.name)
        messages.success(request, "Model-specific interval removed.")
    elif errs or not model:
        messages.error(request, errs[0] if errs else "Select an RO model.")
    else:
        ModelComponentInterval.objects.update_or_create(ro_model=model, component_type=ct, defaults={"interval_days": int(days)})
        audit.log("maintenance", "model_interval_set", request=request, record_ref=ct.name, updated={"model": model.name, "days": int(days)})
        messages.success(request, f"Interval for {model.name} set to {int(days)} days (applies to newly scheduled maintenance).")
    return redirect("maintenance:component_detail", pk=pk)


# ================================================================== machine components (admin override §15.3)
@owner_required
@require_POST
def unit_component_add(request, unit_pk):
    unit = get_object_or_404(ROUnit, pk=unit_pk)
    errs = []
    ct = ComponentType.objects.filter(pk=request.POST.get("component_type"), is_active=True).first() if (request.POST.get("component_type") or "").isdigit() else None
    d = parse_date_field(request.POST.get("installation_date"), "Installation date", errs)
    try:
        if errs or not ct:
            raise svc.MaintenanceError(errs[0] if errs else "Choose a component.")
        svc.install_component(unit, ct, installation_date=d, user=request.user, source="manual")
        messages.success(request, f"{ct.name} is now tracked on {unit.unit_id}.")
    except svc.MaintenanceError as e:
        messages.error(request, str(e))
    return redirect("machines:unit_detail", pk=unit_pk)


@owner_required
@require_POST
def unit_component_override(request, pk):
    comp = get_object_or_404(ROUnitComponent, pk=pk)
    raw = (request.POST.get("interval_days") or "").strip()
    errs = []
    days = None if not raw else int(parse_decimal(raw, "Interval", errs, positive=True, max_=3650) or 0)
    try:
        if errs:
            raise svc.MaintenanceError(errs[0])
        svc.override_interval(pk, days, user=request.user)
        messages.success(request, "Interval updated; next maintenance date recalculated." if days else "Override removed; the standard interval applies again.")
    except svc.MaintenanceError as e:
        messages.error(request, str(e))
    return redirect("machines:unit_detail", pk=comp.ro_unit_id)


# ================================================================== schedules (§15.5)
@owner_required
def schedule_list(request):
    bucket = request.GET.get("bucket", "")
    qs = MaintenanceSchedule.objects.select_related("ro_unit__customer", "ro_unit__ro_model", "component_type", "unit_component__last_technician__profile")
    if request.GET.get("show") != "all":
        qs = svc.bucket_filter(qs, bucket)
    listing = build_listing(
        request, qs, per_page=15, default_sort="due_date", date_field="due_date",
        search_fields=("maintenance_number", "ro_unit__unit_id", "ro_unit__serial_number", "ro_unit__customer__name", "component_type__name"),
        sort_map={"number": "maintenance_number", "due": "due_date", "customer": "ro_unit__customer__name", "component": "component_type__name", "status": "status"},
        filters=[{"name": "customer", "label": "Customer", "field": "ro_unit__customer_id", "choices": [(c.pk, c.name) for c in Customer.objects.order_by("name")]},
                 {"name": "component", "label": "Component", "field": "component_type_id", "choices": [(c.pk, c.name) for c in ComponentType.objects.order_by("name")]},
                 {"name": "tech", "label": "Technician", "field": "unit_component__last_technician_id", "choices": [(t.pk, t.profile.full_name) for t in User.objects.filter(role__code="technician").select_related("profile")]},
                 {"name": "status", "label": "Status", "field": "status", "choices": MaintenanceSchedule.STATUS}])
    counts = svc.bucket_counts()
    return render(request, "maintenance/schedule_list.html", {"listing": listing, "buckets": [(k, t, counts.get(k)) for k, t in BUCKETS], "bucket": bucket, "today": timezone.localdate()})


@owner_required
def schedule_detail(request, pk):
    s = get_object_or_404(MaintenanceSchedule.objects.select_related("ro_unit__customer", "ro_unit__ro_model__brand", "component_type", "unit_component", "completed_job"), pk=pk)
    return render(request, "maintenance/schedule_detail.html", {"s": s, "reminders": s.reminders.order_by("created_at"), "history": s.unit_component.history.select_related("technician__profile")[:8], "today": timezone.localdate()})


@owner_required
@require_POST
def schedule_reschedule(request, pk):
    errs = []
    d = parse_date_field(request.POST.get("due_date"), "New due date", errs, allow_future=True)
    try:
        if errs:
            raise svc.MaintenanceError(errs[0])
        svc.reschedule(pk, d, request.POST.get("reason", ""), user=request.user)
        messages.success(request, "Maintenance date changed.")
    except svc.MaintenanceError as e:
        messages.error(request, str(e))
    return redirect("maintenance:schedule_detail", pk=pk)


@owner_required
@require_POST
def schedule_cancel(request, pk):
    try:
        svc.cancel_schedule(pk, request.POST.get("reason", ""), user=request.user)
        messages.success(request, "Schedule cancelled.")
    except svc.MaintenanceError as e:
        messages.error(request, str(e))
    return redirect("maintenance:schedule_detail", pk=pk)


@owner_required
@require_POST
def run_reminders(request):
    out = svc.process_reminders()
    audit.log("maintenance", "reminders_run", request=request, updated=out)
    messages.success(request, "Reminders processed: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in out.items()))
    return redirect(request.POST.get("next") or "maintenance:schedule_list")


# ================================================================== warranties (§16)
WARRANTY_STATUSES = [("not_started", "Not Started"), ("active", "Active"), ("expiring_soon", "Expiring Soon"), ("expired", "Expired"), ("voided", "Voided")]


@owner_required
def warranty_list(request):
    qs = Warranty.objects.select_related("customer", "ro_unit__ro_model")
    status = request.GET.get("wstatus", "")
    if status:
        qs = svc.warranty_queryset(qs, status)
    listing = build_listing(
        request, qs, per_page=15, default_sort="end_date", date_field="end_date",
        search_fields=("warranty_number", "serial_number", "customer__name", "customer__customer_id", "ro_unit__unit_id"),
        sort_map={"number": "warranty_number", "customer": "customer__name", "start": "start_date", "end": "end_date", "type": "warranty_type"},
        filters=[{"name": "wstatus", "label": "Status", "field": None, "choices": WARRANTY_STATUSES}, {"name": "type", "label": "Type", "field": "warranty_type", "choices": Warranty.TYPES}])
    return render(request, "maintenance/warranty_list.html", {"listing": listing})


@owner_required
def warranty_detail(request, pk):
    w = get_object_or_404(Warranty.objects.select_related("customer", "ro_unit__ro_model__brand", "product"), pk=pk)
    return render(request, "maintenance/warranty_detail.html", {"w": w, "reminders": w.reminders.order_by("-stage")})


def _warranty_form(request, w=None):
    errors, form = [], {}
    units = ROUnit.objects.exclude(status="deactivated").select_related("customer", "ro_model").order_by("unit_id")
    if request.method == "POST":
        p = form = request.POST
        unit = w.ro_unit if w else (units.filter(pk=p.get("ro_unit")).first() if (p.get("ro_unit") or "").isdigit() else None)
        s = parse_date_field(p.get("start_date"), "Start date", errors, allow_future=True, required=False)
        e = parse_date_field(p.get("end_date"), "End date", errors, allow_future=True, required=False)
        if not unit:
            errors.append("Select the machine.")
        if not errors:
            try:
                w = svc.save_warranty(warranty=w, ro_unit=unit, warranty_type=p.get("warranty_type", ""), start_date=s, end_date=e, terms=v.clean_str(p.get("terms")), user=request.user)
                messages.success(request, f"Warranty {w.warranty_number} saved.")
                return redirect("maintenance:warranty_detail", pk=w.pk)
            except svc.MaintenanceError as ex:
                errors.append(str(ex))
    elif w:
        form = {"warranty_type": w.warranty_type, "start_date": w.start_date.isoformat() if w.start_date else "", "end_date": w.end_date.isoformat() if w.end_date else "", "terms": w.terms}
    return render(request, "maintenance/warranty_form.html", {"form": form, "errors": errors, "w": w, "units": units, "types": Warranty.TYPES})


@owner_required
def warranty_create(request):
    return _warranty_form(request)


@owner_required
def warranty_edit(request, pk):
    return _warranty_form(request, get_object_or_404(Warranty, pk=pk))


@owner_required
@require_POST
def warranty_void(request, pk):
    try:
        svc.void_warranty(pk, request.POST.get("reason", ""), user=request.user)
        messages.success(request, "Warranty voided.")
    except svc.MaintenanceError as e:
        messages.error(request, str(e))
    return redirect("maintenance:warranty_detail", pk=pk)
