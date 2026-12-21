"""Service request / job business rules (PDF §13-14, §10.3, §16.4). Views stay thin; every state change goes through here."""
import os
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.dispatch import Signal
from django.utils import timezone

from accounts.models import User
from audit import services as audit
from core.numbering import next_number
from inventory import services as inventory
from inventory.services import StockError
from machines import services as machines
from machines.services import MachineError
from notifications.services import notify, notify_owners

from .models import (JOB_TYPES, JobAssignment, JobServiceItem, JobSparePart, JobStatusHistory, RequestStatusHistory, ServiceCompletionReport, ServiceImage, ServiceJob,
                     ServiceRequest)

# Sent inside complete_job's transaction (maintenance schedule / billing hooks on Day 6 connect here).
job_completed = Signal()  # kwargs: job, parts (issued JobSparePart list), user


class ServiceError(Exception):
    pass


ERRORS = (ServiceError, StockError, MachineError)

REQUEST_TRANSITIONS = {
    "new": {"under_review", "approved", "rejected", "cancelled"},
    "under_review": {"approved", "rejected", "cancelled", "waiting_customer"},
    "waiting_customer": {"under_review", "approved", "in_progress", "cancelled"},
    "approved": {"assigned", "cancelled"},
    "assigned": {"in_progress", "approved", "cancelled"},
    "in_progress": {"waiting_customer", "waiting_spare_parts", "completed", "approved"},
    "waiting_spare_parts": {"in_progress", "approved"},
    "completed": set(), "cancelled": set(), "rejected": set(),
}
JOB_TRANSITIONS = {
    "assigned": {"accepted", "cancelled"},
    "accepted": {"in_progress", "cancelled", "assigned"},
    "in_progress": {"on_hold", "waiting_spare_parts", "waiting_customer", "submitted_for_review", "cancelled", "assigned"},
    "on_hold": {"in_progress", "cancelled", "assigned"},
    "waiting_spare_parts": {"in_progress", "cancelled", "assigned"},
    "waiting_customer": {"in_progress", "cancelled", "assigned"},
    "submitted_for_review": {"completed", "rejected_for_rework", "cancelled"},
    "rejected_for_rework": {"in_progress", "cancelled", "assigned"},
    "completed": set(), "cancelled": set(),
}
TECH_ACTIONS = {  # action -> (from statuses, to status)
    "accept": ({"assigned"}, "accepted"),
    "start": ({"accepted", "rejected_for_rework"}, "in_progress"),
    "hold": ({"in_progress"}, "on_hold"),
    "waiting_parts": ({"in_progress"}, "waiting_spare_parts"),
    "waiting_customer": ({"in_progress"}, "waiting_customer"),
    "resume": ({"on_hold", "waiting_spare_parts", "waiting_customer"}, "in_progress"),
}
EDITABLE = ("in_progress", "on_hold", "waiting_spare_parts", "waiting_customer")
JOB_TO_REQUEST = {"assigned": "assigned", "accepted": "assigned", "in_progress": "in_progress", "on_hold": "in_progress", "rejected_for_rework": "in_progress",
                  "submitted_for_review": "in_progress", "waiting_spare_parts": "waiting_spare_parts", "waiting_customer": "waiting_customer", "completed": "completed"}
REQ_TO_JOB_TYPE = {"repair": "repair", "general_service": "general_service", "filter_replacement": "filter_replacement", "membrane_replacement": "filter_replacement",
                   "installation": "installation", "inspection": "inspection", "other_maintenance": "preventive_maintenance"}
COVERAGE_DECISION_TYPES = {"repair", "membrane_replacement"}   # warranty coverage must be decided explicitly (§16.4)
CONSUMPTION_TXN = {"installation": "installation_consumption", "filter_replacement": "filter_consumption", "preventive_maintenance": "filter_consumption"}


def _label(choices, key):
    return dict(choices).get(key, key)


def warranty_summary(unit):
    """Product + component warranties for display and coverage checks during request processing (§16.4)."""
    w = unit.product_warranty
    comps = [c for c in unit.warranties.filter(warranty_type="component", is_voided=False) if c.status in ("active", "expiring_soon")]
    product_ok = bool(w and w.status in ("active", "expiring_soon"))
    return {"warranty": w, "status": w.status if w else "none", "components": comps, "covered": product_ok or bool(comps), "product_covered": product_ok}


# ------------------------------------------------------------------ requests
def _req_history(req, frm, to, user, note=""):
    RequestStatusHistory.objects.create(service_request=req, from_status=frm, to_status=to, changed_by=user, note=note[:300])


@transaction.atomic
def create_request(*, customer, ro_unit, request_type, description, problem_category="other", priority="normal", preferred_date=None, address="", source="customer", user=None, status="new",
                   coverage=None):
    ro_unit = type(ro_unit).objects.select_related("ro_model__brand").get(pk=ro_unit.pk)   # always judge the live record
    if ro_unit.customer_id != customer.pk:
        raise ServiceError("The selected machine does not belong to this customer.")
    if ro_unit.status == "deactivated" or ro_unit.verification_status != "verified":
        raise ServiceError("Service cannot be requested for a deactivated or unverified machine.")
    if request_type not in dict(ServiceRequest._meta.get_field("request_type").choices):
        raise ServiceError("Choose a valid request type.")
    if not description.strip():
        raise ServiceError("Describe the problem or the work required.")
    if preferred_date and preferred_date < timezone.localdate():
        raise ServiceError("The preferred visit date cannot be in the past.")
    if coverage is None:
        coverage = "pending" if request_type in COVERAGE_DECISION_TYPES else "not_applicable"
    req = ServiceRequest.objects.create(request_number=next_number("service_request"), customer=customer, ro_unit=ro_unit, request_type=request_type, problem_category=problem_category,
                                        problem_description=description.strip(), priority=priority, preferred_date=preferred_date, service_address=address or ro_unit.installation_address,
                                        status=status, coverage=coverage, source=source, created_by=user)
    _req_history(req, "", status, user, "Request created")
    audit.log("service", "request_created", user=user, record_ref=req.request_number, updated={"customer": customer.customer_id, "unit": ro_unit.unit_id, "type": request_type})
    return req


def notify_request_created(req):
    if req.customer.user and req.source != "system":
        notify(req.customer.user, "Service request received", f"We received your request {req.request_number} for {req.ro_unit.unit_id}. We will review it shortly.", notif_type="service",
               module="service", record_id=req.pk, record_ref=req.request_number, dedupe_key=f"req_received:{req.pk}")
    notify_owners("New service request", f"{req.request_number}: {req.get_request_type_display()} for {req.customer.name} ({req.ro_unit.unit_id}).", notif_type="service", module="service",
                  record_id=req.pk, record_ref=req.request_number, email=False, dedupe_key=f"req_new:{req.pk}")


@transaction.atomic
def set_request_status(req_id, new, *, user=None, note=""):
    req = ServiceRequest.objects.select_for_update().get(pk=req_id)
    if new not in REQUEST_TRANSITIONS.get(req.status, set()):
        raise ServiceError(f"A request that is '{req.get_status_display()}' cannot be moved to '{_label(ServiceRequest.STATUS, new)}'.")
    if new in ("rejected", "cancelled") and not note.strip():
        raise ServiceError("A reason is required.")
    if new == "approved" and req.status != "assigned" and req.request_type in COVERAGE_DECISION_TYPES and req.coverage == "pending":
        raise ServiceError("Decide warranty coverage (warranty-eligible or paid) before approving this repair request.")
    frm = req.status
    req.status = new
    req.save(update_fields=["status"])
    _req_history(req, frm, new, user, note)
    audit.log("service", "request_status", user=user, record_ref=req.request_number, previous={"status": frm}, updated={"status": new}, remarks=note)
    return req


def notify_request_status(req, new, note=""):
    u = req.customer.user
    if not u:
        return
    msgs = {"approved": ("Service request approved", f"Your request {req.request_number} has been approved. A technician will be assigned soon."),
            "rejected": ("Service request rejected", f"Your request {req.request_number} could not be accepted. Reason: {note}"),
            "cancelled": ("Service request cancelled", f"Your request {req.request_number} was cancelled.")}
    if new in msgs:
        notify(u, msgs[new][0], msgs[new][1], notif_type="service", module="service", record_id=req.pk, record_ref=req.request_number, dedupe_key=f"req_{new}:{req.pk}")


@transaction.atomic
def decide_coverage(req_id, coverage, *, user=None, note=""):
    req = ServiceRequest.objects.select_for_update().get(pk=req_id)
    if req.status in ("completed", "cancelled", "rejected"):
        raise ServiceError("This request is closed.")
    if coverage not in ("warranty", "paid"):
        raise ServiceError("Choose warranty-eligible or paid service.")
    if coverage == "warranty" and not warranty_summary(req.ro_unit)["covered"]:
        raise ServiceError("This machine has no active product warranty, so the repair cannot be approved as warranty-eligible. Treat it as a paid service.")
    before = req.coverage
    req.coverage, req.coverage_note, req.coverage_decided_by = coverage, note[:300], user
    req.save(update_fields=["coverage", "coverage_note", "coverage_decided_by"])
    req.jobs.filter(status__in=ServiceJob.ACTIVE).update(coverage=coverage)
    audit.log("service", "coverage_decided", user=user, record_ref=req.request_number, previous={"coverage": before}, updated={"coverage": coverage}, remarks=note)
    return req


def _sync_request(req, user, note=""):
    """Request status follows its jobs (assigned / in progress / waiting / completed; back to Approved if all jobs cancelled)."""
    if not req:
        return
    req = ServiceRequest.objects.select_for_update().get(pk=req.pk)
    if req.status in ("completed", "cancelled", "rejected"):
        return
    jobs = list(req.jobs.exclude(status="cancelled").order_by("-id"))
    target = "approved" if not jobs else JOB_TO_REQUEST[jobs[0].status]
    if any(j.status == "completed" for j in jobs):
        target = "completed"
    if target != req.status:
        frm = req.status
        req.status = target
        req.save(update_fields=["status"])
        _req_history(req, frm, target, user, note)


# ------------------------------------------------------------------ jobs
def _job_history(job, frm, to, user, note=""):
    JobStatusHistory.objects.create(job=job, from_status=frm, to_status=to, changed_by=user, note=note[:300])


def _set_job_status(job, new, user, note=""):
    if new not in JOB_TRANSITIONS.get(job.status, set()):
        raise ServiceError(f"A job that is '{job.get_status_display()}' cannot move to '{_label(ServiceJob.STATUS, new)}'.")
    frm = job.status
    job.status = new
    job.save(update_fields=["status"])
    _job_history(job, frm, new, user, note)
    audit.log("service", "job_status", user=user, record_ref=job.job_number, previous={"status": frm}, updated={"status": new}, remarks=note)
    _sync_request(job.service_request, user, f"Job {job.job_number}: {new}")


def _active_technician(tech):
    if not tech or tech.role_code != "technician" or not tech.is_active:
        raise ServiceError("Select an active technician.")
    return tech


@transaction.atomic
def create_job(*, job_type, customer, ro_unit, technician, scheduled_date, scheduled_time=None, address="", priority="normal", description="", service_request=None, user=None):
    ro_unit = type(ro_unit).objects.get(pk=ro_unit.pk)
    if ro_unit.customer_id != customer.pk:
        raise ServiceError("The machine does not belong to the selected customer.")
    if ro_unit.status == "deactivated":
        raise ServiceError("The machine is deactivated.")
    if job_type not in dict(JOB_TYPES):
        raise ServiceError("Choose a valid job type.")
    _active_technician(technician)
    if scheduled_date < timezone.localdate():
        raise ServiceError("The scheduled date cannot be in the past.")
    coverage = "paid"
    if service_request:
        service_request = ServiceRequest.objects.select_for_update().get(pk=service_request.pk)
        if service_request.status in ("completed", "cancelled", "rejected"):
            raise ServiceError("The service request is closed.")
        if service_request.ro_unit_id != ro_unit.pk:
            raise ServiceError("The job's machine must match the service request.")
        if service_request.request_type in COVERAGE_DECISION_TYPES and service_request.coverage == "pending":
            raise ServiceError("Decide warranty coverage on the service request before assigning a technician.")
        coverage = service_request.coverage if service_request.coverage != "pending" else "paid"
    elif job_type == "installation":
        coverage = "not_applicable"
    job = ServiceJob.objects.create(job_number=next_number("job"), job_type=job_type, service_request=service_request, customer=customer, ro_unit=ro_unit, technician=technician,
                                    scheduled_date=scheduled_date, scheduled_time=scheduled_time, service_address=address or ro_unit.installation_address, priority=priority,
                                    description=description, coverage=coverage, created_by=user)
    JobAssignment.objects.create(job=job, technician=technician, assigned_by=user, reason="Initial assignment")
    _job_history(job, "", "assigned", user, "Job created and assigned")
    if service_request:   # walk the request through valid transitions: ... -> approved -> assigned
        for step in ("under_review", "approved"):
            if service_request.status in ("new",) and step == "under_review":
                set_request_status(service_request.pk, "under_review", user=user, note="Auto: job created")
                service_request.refresh_from_db()
            if service_request.status in ("new", "under_review", "waiting_customer") and step == "approved":
                set_request_status(service_request.pk, "approved", user=user, note="Approved when job was created")
                service_request.refresh_from_db()
        _sync_request(service_request, user, f"Job {job.job_number} created")
    audit.log("service", "job_created", user=user, record_ref=job.job_number, updated={"type": job_type, "technician": technician.username, "unit": ro_unit.unit_id, "date": str(scheduled_date)})
    return job


def notify_job_assigned(job, *, reassigned_from=None):
    t = job.technician
    when = f"{job.scheduled_date:%d-%m-%Y}" + (f" {job.scheduled_time:%H:%M}" if job.scheduled_time else "")
    notify(t, "Job reassigned to you" if reassigned_from else "New job assignment", f"{job.job_number}: {job.get_job_type_display()} for {job.customer.name} on {when}. Priority: {job.get_priority_display()}.",
           notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number, dedupe_key=f"job_assign:{job.pk}:{job.assignments.count()}")
    if reassigned_from:
        notify(reassigned_from, "Job reassigned", f"{job.job_number} has been reassigned to another technician.", notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number,
               dedupe_key=f"job_unassign:{job.pk}:{job.assignments.count()}")
    u = job.customer.user
    if u:
        if job.job_type == "installation":
            notify(u, "Installation scheduled", f"Installation of {job.ro_unit.unit_id} is scheduled for {when}. Technician: {t.display_name} ({t.mobile or 'contact via office'}).", notif_type="service", module="service",
                   record_id=job.pk, record_ref=job.job_number, dedupe_key=f"cust_install_sched:{job.pk}:{job.assignments.count()}")
        else:
            notify(u, "Technician assigned", f"{t.display_name} ({t.mobile or 'contact via office'}) has been assigned to your request {job.service_request.request_number if job.service_request else job.job_number}.",
                   notif_type="service", module="service", record_id=job.pk, record_ref=job.job_number, dedupe_key=f"cust_tech_assigned:{job.pk}:{job.assignments.count()}")
            notify(u, "Technician visit scheduled", f"Your service visit ({job.job_number}) is scheduled for {when}.", notif_type="service", module="service", record_id=job.pk,
                   record_ref=job.job_number, dedupe_key=f"cust_visit:{job.pk}:{job.assignments.count()}")


@transaction.atomic
def reassign_job(job_id, technician, *, user=None, reason=""):
    job = ServiceJob.objects.select_for_update().get(pk=job_id)
    if job.status in ("completed", "cancelled", "submitted_for_review"):
        raise ServiceError("This job can no longer be reassigned.")
    _active_technician(technician)
    if technician.pk == job.technician_id:
        raise ServiceError("The job is already assigned to this technician.")
    old = job.technician
    job.assignments.filter(ended_at__isnull=True).update(ended_at=timezone.now())
    JobAssignment.objects.create(job=job, technician=technician, assigned_by=user, reason=reason or "Reassigned")
    job.technician = technician
    job.save(update_fields=["technician"])
    if job.status != "assigned":
        _set_job_status(job, "assigned", user, f"Reassigned to {technician.username}")
    else:
        _job_history(job, "assigned", "assigned", user, f"Reassigned to {technician.username}")
    audit.log("service", "job_reassigned", user=user, record_ref=job.job_number, previous={"technician": old.username}, updated={"technician": technician.username}, remarks=reason)
    return job, old


@transaction.atomic
def update_job(job_id, *, scheduled_date, scheduled_time, priority, description, user=None):
    job = ServiceJob.objects.select_for_update().get(pk=job_id)
    if not job.is_active or job.status == "submitted_for_review":
        raise ServiceError("This job can no longer be changed.")
    if scheduled_date < timezone.localdate() and scheduled_date != job.scheduled_date:
        raise ServiceError("The scheduled date cannot be in the past.")
    changes = {"schedule": (scheduled_date, scheduled_time) != (job.scheduled_date, job.scheduled_time), "priority": priority != job.priority}
    before = {"date": str(job.scheduled_date), "time": str(job.scheduled_time), "priority": job.priority}
    job.scheduled_date, job.scheduled_time, job.priority, job.description = scheduled_date, scheduled_time, priority, description
    if changes["schedule"]:
        job.reschedule_count += 1
    job.save()
    if any(changes.values()):
        audit.log("service", "job_updated", user=user, record_ref=job.job_number, previous=before, updated={"date": str(scheduled_date), "time": str(scheduled_time), "priority": priority})
    return job, changes


def notify_job_changes(job, changes):
    if changes.get("schedule"):
        when = f"{job.scheduled_date:%d-%m-%Y}" + (f" {job.scheduled_time:%H:%M}" if job.scheduled_time else "")
        notify(job.technician, "Schedule change", f"{job.job_number} is rescheduled to {when}.", notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number,
               dedupe_key=f"job_sched:{job.pk}:{job.reschedule_count}")
        if job.customer.user:
            notify(job.customer.user, "Visit rescheduled", f"Your service visit {job.job_number} is now scheduled for {when}.", notif_type="service", module="service", record_id=job.pk,
                   record_ref=job.job_number, dedupe_key=f"cust_sched:{job.pk}:{job.reschedule_count}")
    if changes.get("priority"):
        notify(job.technician, "Job priority changed", f"{job.job_number} priority is now {job.get_priority_display()}.", notif_type="job", module="service", record_id=job.pk,
               record_ref=job.job_number, dedupe_key=f"job_prio:{job.pk}:{job.priority}:{job.reschedule_count}:{job.history.count()}")


def _release_parts(job):
    for part in job.spare_parts.filter(status="reserved").select_related("reservation"):
        if part.reservation_id:
            inventory.release_reservation(part.reservation)
        part.status, part.reservation = "selected", None
        part.save(update_fields=["status", "reservation"])


@transaction.atomic
def cancel_job(job_id, *, user=None, reason=""):
    job = ServiceJob.objects.select_for_update().get(pk=job_id)
    if not reason.strip():
        raise ServiceError("A reason is required to cancel a job.")
    _release_parts(job)
    _set_job_status(job, "cancelled", user, reason)
    return job


def notify_job_cancelled(job, reason):
    notify(job.technician, "Job cancelled", f"{job.job_number} has been cancelled. {reason}", notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number,
           dedupe_key=f"job_cancel:{job.pk}")


# ------------------------------------------------------------------ technician work
def _own_job(job_id, tech, lock=True):
    qs = ServiceJob.objects.select_for_update() if lock else ServiceJob.objects
    job = qs.filter(pk=job_id, technician=tech).first()
    if not job:
        raise ServiceError("Job not found.")   # views translate to 404; no leakage of other technicians' jobs
    return job


@transaction.atomic
def technician_action(job_id, tech, action, note=""):
    job = _own_job(job_id, tech)
    if action not in TECH_ACTIONS:
        raise ServiceError("Unknown action.")
    allowed_from, to = TECH_ACTIONS[action]
    if job.status not in allowed_from:
        raise ServiceError(f"You cannot do that while the job is '{job.get_status_display()}'.")
    if to in ("on_hold", "waiting_spare_parts", "waiting_customer") and not note.strip():
        raise ServiceError("Please add a note explaining why.")
    if to == "in_progress" and not job.started_at:
        job.started_at = timezone.now()
        job.save(update_fields=["started_at"])
    _set_job_status(job, to, tech, note)
    return job


def notify_tech_action(job, action):
    if action == "accept":
        notify_owners("Job accepted", f"{job.technician.display_name} accepted {job.job_number} ({job.customer.name}).", notif_type="job", module="service", record_id=job.pk,
                      record_ref=job.job_number, email=False, dedupe_key=f"job_accept:{job.pk}:{job.assignments.count()}")


@transaction.atomic
def save_work(job_id, tech, *, inspection_notes, diagnosis, work_performed, service_notes, completion_remarks, service_ids):
    job = _own_job(job_id, tech)
    if job.status not in EDITABLE:
        raise ServiceError("Start the job before recording work (and resume it if it is on hold).")
    from masters.models import ServiceMaster
    services = list(ServiceMaster.objects.filter(pk__in=service_ids, is_active=True))
    job.inspection_notes, job.diagnosis, job.work_performed = inspection_notes.strip(), diagnosis.strip(), work_performed.strip()
    job.service_notes, job.completion_remarks = service_notes.strip(), completion_remarks.strip()
    job.save()
    keep = {s.pk for s in services}
    job.service_items.exclude(service_id__in=keep).delete()
    for s in services:
        JobServiceItem.objects.get_or_create(job=job, service=s, defaults={"standard_charge": s.standard_charge})
    audit.log("service", "job_work_saved", user=tech, record_ref=job.job_number, updated={"services": len(services)})
    return job


@transaction.atomic
def add_spare_part(job_id, tech, product, quantity, replaced_component=""):
    job = _own_job(job_id, tech)
    if job.status not in EDITABLE:
        raise ServiceError("Spare parts can be selected only while the job is in progress.")
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ServiceError("Quantity must be greater than zero.")
    if not product.is_active or product.product_type == "complete_unit":
        raise ServiceError("Choose an active spare part, filter, consumable or accessory.")
    existing = job.spare_parts.filter(product=product).first()
    total = quantity + (existing.quantity if existing else 0)
    avail = inventory.available_stock(product)
    if total > avail:
        raise ServiceError(f"Insufficient stock for {product.name}: available {avail:g}, requested {total:g}.")
    if existing:
        existing.quantity, existing.replaced_component = total, replaced_component or existing.replaced_component
        existing.save()
        part = existing
    else:
        part = JobSparePart.objects.create(job=job, product=product, quantity=quantity, replaced_component=replaced_component.strip()[:100])
    audit.log("service", "job_part_selected", user=tech, record_ref=job.job_number, updated={"product": product.code, "qty": str(total)})
    return part


@transaction.atomic
def remove_spare_part(job_id, tech, part_id):
    job = _own_job(job_id, tech)
    if job.status not in EDITABLE:
        raise ServiceError("Spare parts can be changed only while the job is in progress.")
    part = job.spare_parts.filter(pk=part_id, status="selected").first()
    if not part:
        raise ServiceError("Part not found.")
    part.delete()


@transaction.atomic
def record_confirmation(job_id, tech, *, mode, name="", note=""):
    job = _own_job(job_id, tech)
    if job.status not in EDITABLE:
        raise ServiceError("Customer confirmation is recorded while the job is in progress.")
    if mode not in ("confirmed", "not_available"):
        raise ServiceError("Choose how the customer's confirmation was captured.")
    if mode == "confirmed" and not name.strip():
        raise ServiceError("Enter the name of the person who confirmed the work.")
    if mode == "not_available" and not note.strip():
        raise ServiceError("Explain why the customer's confirmation could not be taken.")
    job.confirmation_mode, job.confirmation_name, job.confirmation_note, job.confirmed_at = mode, name.strip(), note.strip()[:300], timezone.now()
    job.save()
    return job


@transaction.atomic
def add_image(*, file, kind, user, job=None, service_request=None, caption=""):
    if bool(job) == bool(service_request):
        raise ServiceError("An image belongs to either a request or a job.")
    if job and kind not in ("before", "after"):
        raise ServiceError("Job photos must be 'before' or 'after'.")
    if job and job.status not in EDITABLE + ("accepted", "rejected_for_rework", "assigned"):
        raise ServiceError("Photos cannot be added to this job now.")
    n = (job.images if job else service_request.images).count()
    if n >= 12:
        raise ServiceError("Maximum 12 photos reached.")
    return ServiceImage.objects.create(job=job, service_request=service_request, kind=kind, file=file, caption=caption[:150], uploaded_by=user)


def completion_problems(job):
    p = []
    if not job.service_items.exists():
        p.append("select at least one service performed")
    if not job.work_performed:
        p.append("describe the work performed")
    if job.job_type in ("repair", "inspection") and not job.diagnosis:
        p.append("record the diagnosis")
    if not job.completion_remarks:
        p.append("add completion remarks")
    if not job.confirmation_mode:
        p.append("record the customer's confirmation")
    return p


@transaction.atomic
def submit_for_review(job_id, tech):
    job = _own_job(job_id, tech)
    if job.status not in ("in_progress",):
        raise ServiceError("Only a job in progress can be submitted for review.")
    problems = completion_problems(job)
    if problems:
        raise ServiceError("Before submitting: " + "; ".join(problems) + ".")
    for part in job.spare_parts.select_for_update().filter(status="selected"):   # reserved (not issued) until the owner approves
        res = inventory.reserve(part.product, part.quantity, reference_type="job", reference_id=job.pk, reference_number=job.job_number)
        part.status, part.reservation = "reserved", res
        part.save(update_fields=["status", "reservation"])
    job.submitted_at = timezone.now()
    job.save(update_fields=["submitted_at"])
    _set_job_status(job, "submitted_for_review", tech, "Submitted for completion review")
    return job


def notify_submitted(job):
    notify_owners("Job submitted for review", f"{job.job_number} ({job.customer.name}) was submitted by {job.technician.display_name}.", notif_type="job", module="service", record_id=job.pk,
                  record_ref=job.job_number, dedupe_key=f"job_submit:{job.pk}:{job.history.count()}")


# ------------------------------------------------------------------ owner review
@transaction.atomic
def reject_for_rework(job_id, *, user=None, note=""):
    job = ServiceJob.objects.select_for_update().get(pk=job_id)
    if job.status != "submitted_for_review":
        raise ServiceError("Only submitted jobs can be sent back for rework.")
    if not note.strip():
        raise ServiceError("Explain what needs to be corrected.")
    _release_parts(job)
    job.review_note = note.strip()[:300]
    job.save(update_fields=["review_note"])
    _set_job_status(job, "rejected_for_rework", user, note)
    return job


def snapshot(job, parts):
    return {"job_number": job.job_number, "job_type": job.get_job_type_display(), "customer": f"{job.customer.name} ({job.customer.customer_id})", "customer_mobile": job.customer.mobile,
            "service_address": job.service_address, "ro_unit": f"{job.ro_unit.unit_id} · {job.ro_unit.ro_model.brand.name} {job.ro_unit.ro_model.name} · S/N {job.ro_unit.serial_number}",
            "technician": f"{job.technician.display_name} ({job.technician.profile.employee_code or job.technician.username})", "service_date": str(timezone.localdate()),
            "scheduled_date": str(job.scheduled_date), "coverage": job.get_coverage_display() if hasattr(job, "get_coverage_display") else job.coverage,
            "problem_reported": job.service_request.problem_description if job.service_request else job.description, "inspection": job.inspection_notes, "diagnosis": job.diagnosis,
            "work_performed": job.work_performed, "services": [s.service.name for s in job.service_items.select_related("service")],
            "spare_parts": [{"code": p.product.code, "name": p.product.name, "qty": f"{p.quantity:g}", "unit": p.product.unit.name} for p in parts],
            "replaced_components": [p.replaced_component for p in parts if p.replaced_component], "service_notes": job.service_notes, "completion_remarks": job.completion_remarks,
            "customer_confirmation": (f"Confirmed by {job.confirmation_name}" if job.confirmation_mode == "confirmed" else f"Not available: {job.confirmation_note}"),
            "confirmed_at": job.confirmed_at.strftime("%d-%m-%Y %H:%M") if job.confirmed_at else "", "photos": job.images.count()}


@transaction.atomic
def complete_job(job_id, *, user=None):
    """Owner approval: issue reserved stock exactly once, create the completion report, activate the machine (installation), close the request."""
    job = ServiceJob.objects.select_for_update().select_related("ro_unit__ro_model__brand", "customer", "technician__profile", "service_request").get(pk=job_id)
    if job.status != "submitted_for_review":
        raise ServiceError("Only jobs submitted for review can be approved.")
    problems = completion_problems(job)
    if problems:
        raise ServiceError("The job record is incomplete: " + "; ".join(problems) + ".")
    txn_type = CONSUMPTION_TXN.get(job.job_type, "repair_consumption")
    issued = []
    for part in job.spare_parts.select_for_update().select_related("product__unit", "reservation"):
        if part.status == "issued":
            issued.append(part)
            continue
        if part.status != "reserved" or not part.reservation_id:
            raise ServiceError(f"{part.product.name} is not reserved. Ask the technician to resubmit.")
        txn = inventory.issue_reservation(part.reservation, txn_type=txn_type, user=user)
        part.status, part.stock_txn = "issued", txn
        part.save(update_fields=["status", "stock_txn"])
        issued.append(part)
    job.completed_at = timezone.now()
    job.review_note = ""
    job.save(update_fields=["completed_at", "review_note"])
    _set_job_status(job, "completed", user, "Approved by owner")
    report = ServiceCompletionReport.objects.create(report_number=next_number("completion_report"), job=job, data=snapshot(job, issued), generated_by=user)
    if job.job_type == "installation":
        machines.activate_unit(job.ro_unit_id, installation_date=timezone.localdate(), technician=job.technician, user=user)
    job_completed.send(sender=ServiceJob, job=job, parts=issued, user=user)
    audit.log("service", "job_completed", user=user, record_ref=job.job_number, updated={"report": report.report_number, "parts": len(issued)})
    return job, report


def notify_completed(job):
    u = job.customer.user
    if u:
        if job.job_type == "installation":
            notify(u, "Installation completed", f"Your RO {job.ro_unit.unit_id} has been installed. Your warranty has started.", notif_type="service", module="service", record_id=job.pk,
                   record_ref=job.job_number, dedupe_key=f"cust_installed:{job.pk}")
        else:
            notify(u, "Service completed", f"Service {job.job_number} for {job.ro_unit.unit_id} is complete.", notif_type="service", module="service", record_id=job.pk,
                   record_ref=job.job_number, dedupe_key=f"cust_completed:{job.pk}")
    notify(job.technician, "Job approved", f"{job.job_number} was approved. Thank you.", notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number,
           dedupe_key=f"tech_approved:{job.pk}")


def notify_rework(job, note):
    notify(job.technician, "Job returned for rework", f"{job.job_number}: {note}", notif_type="job", module="service", record_id=job.pk, record_ref=job.job_number,
           dedupe_key=f"tech_rework:{job.pk}:{job.history.count()}")


# ------------------------------------------------------------------ installation hook (sales.signals.sale_confirmed)
def create_installation_requests(sender, sale, units, user, **kw):
    """One approved Installation request per sold machine; the owner then assigns a technician (workflow §26.1)."""
    for u in units:
        req = create_request(customer=sale.customer, ro_unit=u, request_type="installation", description=f"Installation of {u.ro_model.name} (S/N {u.serial_number}) – sale {sale.sale_number}",
                             problem_category="installation", priority="normal", address=u.installation_address, source="system", user=user, status="approved", coverage="not_applicable")
        audit.log("service", "installation_requested", user=user, record_ref=req.request_number, remarks=f"From {sale.sale_number}")
