from datetime import timedelta

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone

from audit import services as audit
from core.numbering import next_number

from .models import ROUnit, UnitHistory, Warranty
from .signals import unit_activated


class MachineError(Exception):
    pass


def add_months(d, months):
    return d + relativedelta(months=months) - timedelta(days=1)  # warranty ends the day before the anniversary


def norm_serial(s):
    return " ".join((s or "").strip().upper().split())


def serial_exists(serial, exclude_pk=None):
    qs = ROUnit.objects.filter(serial_number__iexact=serial)
    return (qs.exclude(pk=exclude_pk) if exclude_pk else qs).exists()


def _history(unit, event, frm="", to="", note="", user=None):
    UnitHistory.objects.create(ro_unit=unit, event=event, from_value=frm, to_value=to, note=note[:300], changed_by=user)


@transaction.atomic
def create_warranty(unit, *, start_date=None, end_date=None, months=None, product=None, warranty_type="product", terms=""):
    months = unit.ro_model.warranty_months if months is None else months
    if start_date and not end_date and months:
        end_date = add_months(start_date, months)
    if start_date and end_date and end_date < start_date:
        raise MachineError("Warranty end date cannot be before the start date.")
    w = Warranty.objects.create(warranty_number=next_number("warranty"), customer=unit.customer, ro_unit=unit, product=product or unit.product, serial_number=unit.serial_number,
                                warranty_type=warranty_type, duration_months=months or 0, start_date=start_date, end_date=end_date, terms=terms)
    return w


@transaction.atomic
def register_unit(*, customer, ro_model, serial_number, installation_address, purchase_date=None, purchase_invoice=None, product=None, installation_date=None,
                  status="pending_installation", technician=None, notes="", source="manual", verification="verified", warranty_start=None, warranty_end=None,
                  start_warranty_now=None, user=None):
    """Registers a machine + its product warranty. start_warranty_now=False keeps the warranty 'Not Started' until installation."""
    serial = norm_serial(serial_number)
    if not serial:
        raise MachineError("Serial number is required.")
    if serial_exists(serial):
        raise MachineError(f"Serial number {serial} is already registered.")
    unit = ROUnit.objects.create(unit_id=next_number("ro_unit"), customer=customer, ro_model=ro_model, product=product, serial_number=serial, purchase_date=purchase_date,
                                 purchase_invoice=purchase_invoice, purchase_invoice_ref=purchase_invoice.invoice_number if purchase_invoice else "",
                                 installation_date=installation_date, installation_address=installation_address, installation_technician=technician, status=status,
                                 verification_status=verification, source=source, machine_notes=notes, created_by=user)
    if ro_model.warranty_months or (warranty_start and warranty_end):
        if start_warranty_now is None:
            start_warranty_now = bool(installation_date or warranty_start)
        start = warranty_start or (installation_date or purchase_date or timezone.localdate()) if start_warranty_now else None
        create_warranty(unit, start_date=start, end_date=warranty_end if start else None)
    _history(unit, "registered", to=status, note=f"Source: {source}", user=user)
    if status == "active":
        unit_activated.send(sender=ROUnit, unit=unit, user=user)
    audit.log("machines", "unit_registered", user=user, record_ref=unit.unit_id, updated={"customer": customer.customer_id, "serial": serial, "source": source})
    return unit


@transaction.atomic
def activate_unit(unit_id, *, installation_date=None, technician=None, user=None):
    """Installation completed: machine becomes Active and a not-started product warranty starts. Safe to call twice."""
    unit = ROUnit.objects.select_for_update().get(pk=unit_id)
    installation_date = installation_date or timezone.localdate()
    before = unit.status
    unit.installation_date = unit.installation_date or installation_date
    if technician:
        unit.installation_technician = technician
    unit.status = "active"
    unit.save()
    for w in unit.warranties.filter(warranty_type="product", start_date__isnull=True, is_voided=False):
        w.start_date = unit.installation_date
        w.end_date = add_months(w.start_date, w.duration_months) if w.duration_months else None
        w.save()
    if before != "active":
        _history(unit, "installed", before, "active", f"Installed on {unit.installation_date:%d-%m-%Y}", user)
        unit_activated.send(sender=ROUnit, unit=unit, user=user)
        audit.log("machines", "unit_activated", user=user, record_ref=unit.unit_id, previous={"status": before}, updated={"status": "active", "installation_date": str(unit.installation_date)})
    return unit


@transaction.atomic
def change_status(unit_id, new_status, *, reason="", user=None, installation_date=None):
    unit = ROUnit.objects.select_for_update().get(pk=unit_id)
    if new_status not in dict(ROUnit.STATUS):
        raise MachineError("Invalid status.")
    if new_status == unit.status:
        raise MachineError("The machine already has this status.")
    if new_status in ("deactivated", "temporarily_inactive") and not reason.strip():
        raise MachineError("A reason is required to deactivate a machine.")
    if unit.status == "pending_installation" and new_status == "active":
        return activate_unit(unit_id, installation_date=installation_date, user=user)
    before = unit.status
    unit.status = new_status
    unit.save(update_fields=["status"])
    _history(unit, "status_change", before, new_status, reason, user)
    audit.log("machines", "unit_status_changed", user=user, record_ref=unit.unit_id, previous={"status": before}, updated={"status": new_status}, remarks=reason)
    return unit


@transaction.atomic
def transfer_unit(unit_id, new_customer, *, reason="", user=None):
    unit = ROUnit.objects.select_for_update().get(pk=unit_id)
    if unit.customer_id == new_customer.pk:
        raise MachineError("The machine already belongs to this customer.")
    if not new_customer.is_active:
        raise MachineError("The new owner is inactive.")
    old = unit.customer
    unit.customer = new_customer
    unit.save(update_fields=["customer"])
    unit.warranties.update(customer=new_customer)
    _history(unit, "transfer", old.customer_id, new_customer.customer_id, reason or f"{old.name} → {new_customer.name}", user)
    audit.log("machines", "unit_transferred", user=user, record_ref=unit.unit_id, previous={"customer": old.customer_id}, updated={"customer": new_customer.customer_id}, remarks=reason)
    return unit


@transaction.atomic
def verify_unit(unit_id, approve, *, user=None, note=""):
    unit = ROUnit.objects.select_for_update().get(pk=unit_id)
    if unit.verification_status != "pending":
        raise MachineError("This machine is not awaiting verification.")
    unit.verification_status = "verified" if approve else "rejected"
    if not approve:
        unit.status = "deactivated"
    unit.save(update_fields=["verification_status", "status"])
    _history(unit, "verification", "pending", unit.verification_status, note, user)
    audit.log("machines", "unit_verified" if approve else "unit_rejected", user=user, record_ref=unit.unit_id, remarks=note)
    if approve and unit.status == "pending_installation" and unit.installation_date and unit.source == "customer":
        activate_unit(unit.pk, installation_date=unit.installation_date, user=user)   # already installed machine: becomes Active, components + warranty start
        unit.refresh_from_db()
    return unit
