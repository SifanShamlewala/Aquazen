"""Component tracking, maintenance scheduling, reminders and warranty management (PDF §15, §16, §20.4)."""
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from audit import services as audit
from core.models import BusinessProfile
from core.numbering import next_number
from machines import services as machines
from machines.models import ROUnit, Warranty
from notifications.services import notify, notify_owners

from .models import (ComponentReplacementHistory, ComponentType, MaintenanceReminder, MaintenanceSchedule, ModelComponentInterval, ROUnitComponent, WarrantyReminder)


class MaintenanceError(Exception):
    pass


OVERDUE_STAGES = (3, 14)   # days after the due date


# ------------------------------------------------------------------ intervals & components
def resolve_interval(unit, ct, override=None):
    """machine override -> RO-model interval for this component -> component standard interval -> model default."""
    if override:
        return override
    mi = ModelComponentInterval.objects.filter(ro_model=unit.ro_model, component_type=ct).first()
    return mi.interval_days if mi else (ct.standard_interval_days or unit.ro_model.filter_interval_days)


def applicable_components(ro_model):
    return [ct for ct in ComponentType.objects.filter(is_active=True).prefetch_related("applicable_models") if not ct.applicable_models.all() or ro_model in ct.applicable_models.all()]


def _new_schedule(comp, due, source, user=None, note=""):
    return MaintenanceSchedule.objects.create(maintenance_number=next_number("maintenance"), ro_unit=comp.ro_unit, unit_component=comp, component_type=comp.component_type,
                                              due_date=due, source=source, note=note, created_by=user)


@transaction.atomic
def install_component(unit, ct, *, installation_date, installed_product=None, technician=None, user=None, source="installation"):
    if ROUnitComponent.objects.filter(ro_unit=unit, component_type=ct, status="active").exists():
        raise MaintenanceError(f"{ct.name} is already tracked on this machine.")
    days = resolve_interval(unit, ct)
    comp, created = ROUnitComponent.objects.get_or_create(ro_unit=unit, component_type=ct, defaults=dict(
        installed_product=installed_product or ct.product, installation_date=installation_date, last_replacement_date=installation_date, interval_days=days,
        next_replacement_date=installation_date + timedelta(days=days), last_technician=technician))
    if not created:   # re-install a previously removed component
        comp.status, comp.installation_date, comp.last_replacement_date, comp.interval_days = "active", installation_date, installation_date, days
        comp.next_replacement_date, comp.installed_product = installation_date + timedelta(days=days), installed_product or ct.product
        comp.save()
    sched = _new_schedule(comp, comp.next_replacement_date, source, user)
    audit.log("maintenance", "component_installed", user=user, record_ref=unit.unit_id, updated={"component": ct.name, "next": str(comp.next_replacement_date), "schedule": sched.maintenance_number})
    return comp, sched


def initialize_components(unit, user=None, on_date=None):
    """Register every applicable component for a newly active machine and create the first schedules (§15.3)."""
    d = on_date or unit.installation_date or unit.purchase_date or timezone.localdate()
    out = []
    for ct in applicable_components(unit.ro_model):
        if not ROUnitComponent.objects.filter(ro_unit=unit, component_type=ct).exists():
            out.append(install_component(unit, ct, installation_date=d, technician=unit.installation_technician, user=user))
    return out


@transaction.atomic
def record_replacement(unit, ct, *, product=None, quantity=1, replacement_date=None, technician=None, job=None, stock_txn=None, notes="", user=None):
    """Replacement workflow (§15.3-15.4, §26.3): history row, new next date, old schedule closed, new schedule, component warranty, customer notice."""
    replacement_date = replacement_date or timezone.localdate()
    comp = ROUnitComponent.objects.select_for_update().filter(ro_unit=unit, component_type=ct).first()
    if comp is None:
        comp, _ = install_component(unit, ct, installation_date=replacement_date, installed_product=product, technician=technician, user=user, source="replacement")
        comp = ROUnitComponent.objects.select_for_update().get(pk=comp.pk)
    if job and ComponentReplacementHistory.objects.filter(unit_component=comp, service_job=job).exists():
        return comp   # idempotent for the same job
    previous = comp.last_replacement_date
    days = resolve_interval(unit, ct, comp.interval_override_days)
    nxt = replacement_date + timedelta(days=days)
    ComponentReplacementHistory.objects.create(ro_unit=unit, unit_component=comp, component_type=ct, replacement_date=replacement_date, previous_replacement_date=previous, product=product,
                                               quantity=quantity, technician=technician, service_job=job, stock_txn=stock_txn, next_replacement_date=nxt, notes=notes[:300])
    comp.last_replacement_date, comp.interval_days, comp.next_replacement_date, comp.status = replacement_date, days, nxt, "active"
    comp.installed_product, comp.last_technician = product or comp.installed_product, technician or comp.last_technician
    if ct.warranty_months:
        w_end = machines.add_months(replacement_date, ct.warranty_months)
        comp.warranty_end_date = w_end
        machines.create_warranty(unit, start_date=replacement_date, end_date=w_end, months=ct.warranty_months, product=product, warranty_type="component", terms=f"{ct.name} component warranty")
    comp.save()
    for s in comp.schedules.filter(status="scheduled"):      # close the schedule this replacement satisfied
        s.status, s.completed_job, s.completed_at = "completed", job, timezone.now()
        s.save(update_fields=["status", "completed_job", "completed_at"])
    sched = _new_schedule(comp, nxt, "replacement", user, f"After replacement on {replacement_date:%d-%m-%Y}")
    audit.log("maintenance", "component_replaced", user=user, record_ref=unit.unit_id, previous={"last": str(previous)}, updated={"component": ct.name, "date": str(replacement_date), "next": str(nxt), "schedule": sched.maintenance_number})
    return comp


def notify_next_schedule(comp):
    u = comp.ro_unit.customer.user
    if u:
        notify(u, "Next maintenance scheduled", f"{comp.component_type.name} on {comp.ro_unit.unit_id} was replaced. Next replacement is due on {comp.next_replacement_date:%d-%m-%Y}.",
               notif_type="maintenance", module="maintenance", record_id=comp.pk, record_ref=comp.ro_unit.unit_id, dedupe_key=f"next_sched:{comp.pk}:{comp.last_replacement_date}")


def _find_component_type(part):
    ct = ComponentType.objects.filter(is_active=True, product=part.product).first()
    if not ct and part.replaced_component:
        ct = ComponentType.objects.filter(is_active=True, name__iexact=part.replaced_component.strip()).first()
    return ct


def on_job_completed(sender, job, parts, user=None, **kw):
    """Connected to service.services.job_completed (runs inside the approval transaction)."""
    if job.job_type == "installation":
        return
    for part in parts:
        ct = _find_component_type(part)
        if ct:
            comp = record_replacement(job.ro_unit, ct, product=part.product, quantity=part.quantity, replacement_date=timezone.localtime(job.completed_at).date() if job.completed_at else None,
                                      technician=job.technician, job=job, stock_txn=part.stock_txn, user=user)
            transaction.on_commit(lambda c=comp: notify_next_schedule(c))


def on_unit_activated(sender, unit, user=None, **kw):
    initialize_components(unit, user)


@transaction.atomic
def override_interval(comp_id, days, user=None):
    comp = ROUnitComponent.objects.select_for_update().select_related("ro_unit", "component_type").get(pk=comp_id)
    if days is not None and days <= 0:
        raise MaintenanceError("The interval must be a positive number of days.")
    before = comp.interval_days
    comp.interval_override_days = days
    comp.interval_days = resolve_interval(comp.ro_unit, comp.component_type, days)
    comp.next_replacement_date = comp.last_replacement_date + timedelta(days=comp.interval_days)
    comp.save()
    comp.schedules.filter(status="scheduled").update(due_date=comp.next_replacement_date)
    audit.log("maintenance", "interval_override", user=user, record_ref=comp.ro_unit.unit_id, previous={"interval": before}, updated={"component": comp.component_type.name, "interval": comp.interval_days})
    return comp


@transaction.atomic
def reschedule(schedule_id, new_date, reason, user=None):
    s = MaintenanceSchedule.objects.select_for_update().get(pk=schedule_id)
    if s.status != "scheduled":
        raise MaintenanceError("Only open schedules can be changed.")
    if not reason.strip():
        raise MaintenanceError("A reason is required to change a maintenance date.")
    old = s.due_date
    s.due_date, s.note = new_date, reason[:300]
    s.save(update_fields=["due_date", "note"])
    ROUnitComponent.objects.filter(pk=s.unit_component_id).update(next_replacement_date=new_date)
    s.reminders.all().delete()   # new date -> reminder stages restart
    audit.log("maintenance", "schedule_changed", user=user, record_ref=s.maintenance_number, previous={"due": str(old)}, updated={"due": str(new_date)}, remarks=reason)
    return s


@transaction.atomic
def cancel_schedule(schedule_id, reason, user=None):
    s = MaintenanceSchedule.objects.select_for_update().get(pk=schedule_id)
    if s.status != "scheduled":
        raise MaintenanceError("Only open schedules can be cancelled.")
    if not reason.strip():
        raise MaintenanceError("A reason is required.")
    s.status, s.note = "cancelled", reason[:300]
    s.save(update_fields=["status", "note"])
    audit.log("maintenance", "schedule_cancelled", user=user, record_ref=s.maintenance_number, remarks=reason)
    return s


# ------------------------------------------------------------------ views over schedules (§15.5)
def bucket_filter(qs, bucket, today=None):
    t = today or timezone.localdate()
    qs = qs.filter(status="scheduled")
    return {"overdue": qs.filter(due_date__lt=t), "today": qs.filter(due_date=t), "7": qs.filter(due_date__gt=t, due_date__lte=t + timedelta(days=7)),
            "15": qs.filter(due_date__gt=t + timedelta(days=7), due_date__lte=t + timedelta(days=15)), "30": qs.filter(due_date__gt=t + timedelta(days=15), due_date__lte=t + timedelta(days=30)),
            "future": qs.filter(due_date__gt=t + timedelta(days=30))}.get(bucket, qs)


def bucket_counts(today=None):
    base = MaintenanceSchedule.objects.filter(ro_unit__status__in=["active", "under_maintenance", "temporarily_inactive"])
    return {k: bucket_filter(base, k, today).count() for k in ("overdue", "today", "7", "15", "30", "future")}


# ------------------------------------------------------------------ reminders (§20.4, §26.7)
def _due_stage(days_until, stages):
    """Stages whose threshold has been reached (days_until <= stage)."""
    return [d for d in stages if days_until <= d]


def process_maintenance_reminders(today):
    stats = {"maintenance_sent": 0, "maintenance_recorded": 0, "overdue_sent": 0}
    biz = BusinessProfile.get()
    stages = biz.maintenance_days or [30, 15, 7, 0]
    scheds = MaintenanceSchedule.objects.filter(status="scheduled", ro_unit__status__in=["active", "under_maintenance"]).select_related("ro_unit__customer__user", "ro_unit__ro_model", "component_type")
    for s in scheds:
        days_until = (s.due_date - today).days
        if days_until >= 0:
            reached = [d for d in _due_stage(days_until, stages)]
            keys = [f"d{d}" for d in reached]
        else:
            overdue_by = -days_until
            reached = [o for o in OVERDUE_STAGES if overdue_by >= o]
            keys = [f"o{o}" for o in reached]
        if not keys:
            continue
        done = set(s.reminders.values_list("stage", flat=True))
        fresh = [k for k in keys if k not in done]
        if not fresh:
            continue
        latest = min(fresh, key=lambda k: int(k[1:])) if days_until >= 0 else max(fresh, key=lambda k: int(k[1:]))   # only the most relevant new stage is announced
        for k in fresh:
            try:
                with transaction.atomic():
                    MaintenanceReminder.objects.create(schedule=s, stage=k, notified=(k == latest))
            except IntegrityError:
                continue
            if k == latest:
                _send_maintenance_notice(s, k, days_until)
                stats["overdue_sent" if k.startswith("o") else "maintenance_sent"] += 1
            else:
                stats["maintenance_recorded"] += 1
    return stats


def _send_maintenance_notice(s, stage, days_until):
    u = s.ro_unit.customer.user
    comp, unit = s.component_type.name, s.ro_unit
    if stage.startswith("o"):
        msg = f"{comp} on {unit.unit_id} is overdue for replacement (was due {s.due_date:%d-%m-%Y}). Please book a service."
        if u:
            notify(u, "Overdue maintenance reminder", msg, notif_type="maintenance", module="maintenance", record_id=s.pk, record_ref=s.maintenance_number, dedupe_key=f"maint:{s.pk}:{stage}")
        notify_owners("Overdue maintenance", f"{s.maintenance_number}: {comp} for {unit.customer.name} ({unit.unit_id}) is {-days_until} days overdue.", notif_type="maintenance", module="maintenance",
                      record_id=s.pk, record_ref=s.maintenance_number, email=False, dedupe_key=f"maint_owner:{s.pk}:{stage}")
    elif u:
        when = "today" if days_until == 0 else f"in {days_until} day{'s' if days_until != 1 else ''} ({s.due_date:%d-%m-%Y})"
        notify(u, "Upcoming filter replacement", f"{comp} on {unit.unit_id} is due {when}. Book a service from your portal.", notif_type="maintenance", module="maintenance", record_id=s.pk,
               record_ref=s.maintenance_number, dedupe_key=f"maint:{s.pk}:{stage}")


def process_warranty_reminders(today):
    stats = {"warranty_sent": 0, "warranty_recorded": 0}
    stages = BusinessProfile.get().warranty_days or [30, 15, 7, 0]
    for w in Warranty.objects.filter(is_voided=False, end_date__isnull=False, end_date__gte=today - timedelta(days=7)).select_related("customer__user", "ro_unit"):
        left = (w.end_date - today).days
        reached = [d for d in stages if left <= d]
        done = set(w.reminders.values_list("stage", flat=True))
        fresh = [d for d in reached if d not in done]
        if not fresh:
            continue
        latest = min(fresh)
        for d in fresh:
            try:
                with transaction.atomic():
                    WarrantyReminder.objects.create(warranty=w, stage=d, notified=(d == latest))
            except IntegrityError:
                continue
            if d != latest:
                stats["warranty_recorded"] += 1
                continue
            stats["warranty_sent"] += 1
            msg = (f"Warranty {w.warranty_number} for {w.ro_unit.unit_id} expires today." if left == 0 else f"Warranty {w.warranty_number} for {w.ro_unit.unit_id} expired on {w.end_date:%d-%m-%Y}."
                   if left < 0 else f"Warranty {w.warranty_number} for {w.ro_unit.unit_id} expires in {left} day{'s' if left != 1 else ''} ({w.end_date:%d-%m-%Y}).")
            if w.customer.user:
                notify(w.customer.user, "Warranty expiration reminder", msg, notif_type="warranty", module="maintenance", record_id=w.pk, record_ref=w.warranty_number, dedupe_key=f"warranty:{w.pk}:{d}")
            notify_owners("Upcoming warranty expiration", f"{w.customer.name}: {msg}", notif_type="warranty", module="maintenance", record_id=w.pk, record_ref=w.warranty_number, email=False,
                          dedupe_key=f"warranty_owner:{w.pk}:{d}")
    return stats


def process_job_reminders(today):
    """Pending service schedules: remind technicians of today's jobs that are not yet accepted."""
    from service.models import ServiceJob
    n = 0
    for j in ServiceJob.objects.filter(scheduled_date=today, status="assigned").select_related("technician", "customer"):
        if notify(j.technician, "Job scheduled today", f"{j.job_number} for {j.customer.name} is scheduled today. Please accept it.", notif_type="job", module="service", record_id=j.pk,
                  record_ref=j.job_number, dedupe_key=f"job_today:{j.pk}:{today}"):
            n += 1
    return {"job_reminders": n}


def process_reminders(today=None):
    """Entry point for `manage.py run_reminders`; safe to run any number of times per day."""
    from notifications.services import retry_failed_emails
    from billing.services import mark_overdue_invoices
    today = today or timezone.localdate()
    out = {}
    out.update(process_maintenance_reminders(today))
    out.update(process_warranty_reminders(today))
    out.update(process_job_reminders(today))
    out["invoices_marked_overdue"] = mark_overdue_invoices()
    tried, ok = retry_failed_emails()
    out["emails_retried"], out["emails_delivered"] = tried, ok
    return out


# ------------------------------------------------------------------ warranty management (§16)
def warranty_queryset(qs, status, today=None):
    t = today or timezone.localdate()
    from core.models import BusinessProfile as B
    soon = max(B.get().warranty_days or [30])
    live = qs.filter(is_voided=False)
    return {"not_started": live.filter(start_date__isnull=True), "expired": live.filter(end_date__lt=t),
            "expiring_soon": live.filter(end_date__gte=t, end_date__lte=t + timedelta(days=soon)), "active": live.filter(start_date__isnull=False, end_date__gt=t + timedelta(days=soon)),
            "voided": qs.filter(is_voided=True)}.get(status, qs)


@transaction.atomic
def save_warranty(*, warranty=None, ro_unit, warranty_type, start_date, end_date, terms="", product=None, user=None):
    if start_date and end_date and end_date < start_date:
        raise MaintenanceError("Warranty end date cannot be before the start date.")
    if bool(start_date) != bool(end_date):
        raise MaintenanceError("Enter both start and end dates, or leave both blank (warranty not started).")
    if warranty_type not in dict(Warranty.TYPES):
        raise MaintenanceError("Choose a warranty type.")
    if warranty is None:
        months = 0
        if start_date:
            months = max(round((end_date - start_date).days / 30.4), 0)
        w = Warranty.objects.create(warranty_number=next_number("warranty"), customer=ro_unit.customer, ro_unit=ro_unit, product=product or ro_unit.product, serial_number=ro_unit.serial_number,
                                    warranty_type=warranty_type, duration_months=months, start_date=start_date, end_date=end_date, terms=terms)
        audit.log("maintenance", "warranty_created", user=user, record_ref=w.warranty_number, updated={"unit": ro_unit.unit_id, "start": str(start_date), "end": str(end_date)})
        return w
    before = {"start": str(warranty.start_date), "end": str(warranty.end_date), "terms": warranty.terms[:80]}
    warranty.start_date, warranty.end_date, warranty.terms, warranty.warranty_type = start_date, end_date, terms, warranty_type
    warranty.save()
    warranty.reminders.all().delete()   # dates changed -> reminder stages restart
    audit.log("maintenance", "warranty_updated", user=user, record_ref=warranty.warranty_number, previous=before, updated={"start": str(start_date), "end": str(end_date), "terms": terms[:80]})
    return warranty


@transaction.atomic
def void_warranty(warranty_id, reason, user=None):
    w = Warranty.objects.select_for_update().get(pk=warranty_id)
    if w.is_voided:
        raise MaintenanceError("The warranty is already voided.")
    if not reason.strip():
        raise MaintenanceError("A reason is required to void a warranty.")
    w.is_voided, w.void_reason = True, reason[:300]
    w.save(update_fields=["is_voided", "void_reason"])
    audit.log("maintenance", "warranty_voided", user=user, record_ref=w.warranty_number, remarks=reason)
    return w
