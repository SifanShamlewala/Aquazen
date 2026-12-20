import os
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q

from customers.models import Customer
from inventory.models import StockReservation, StockTransaction
from machines.models import ROUnit
from masters.models import Product, ServiceMaster

PRIORITIES = [("low", "Low"), ("normal", "Normal"), ("high", "High"), ("urgent", "Urgent")]
REQUEST_TYPES = [("repair", "Repair"), ("general_service", "General Service"), ("filter_replacement", "Filter Replacement"), ("membrane_replacement", "Membrane Replacement"),
                 ("installation", "Installation"), ("inspection", "Inspection"), ("other_maintenance", "Other Maintenance")]
PROBLEM_CATEGORIES = [("not_purifying", "Not purifying / poor water quality"), ("low_flow", "Low water flow"), ("leakage", "Water leakage"), ("no_power", "No power / not switching on"),
                      ("noise", "Unusual noise"), ("taste_smell", "Bad taste or smell"), ("maintenance", "Routine maintenance"), ("installation", "Installation"), ("other", "Other")]
JOB_TYPES = [("installation", "New RO Installation"), ("repair", "RO Repair"), ("filter_replacement", "Filter Replacement"), ("general_service", "General Servicing"),
             ("preventive_maintenance", "Preventive Maintenance"), ("inspection", "Inspection")]


def private_storage():
    return FileSystemStorage(location=str(settings.PRIVATE_ROOT))


def image_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"service/{uuid.uuid4().hex}{ext}"   # never trusts the client file name


class ServiceRequest(models.Model):
    STATUS = [("new", "New"), ("under_review", "Under Review"), ("approved", "Approved"), ("assigned", "Assigned"), ("in_progress", "In Progress"), ("waiting_customer", "Waiting for Customer"),
              ("waiting_spare_parts", "Waiting for Spare Parts"), ("completed", "Completed"), ("cancelled", "Cancelled"), ("rejected", "Rejected")]
    COVERAGE = [("pending", "Pending decision"), ("warranty", "Warranty-eligible repair"), ("paid", "Paid service"), ("not_applicable", "Not applicable")]
    request_number = models.CharField(max_length=24, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="service_requests")
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="service_requests")
    request_type = models.CharField(max_length=22, choices=REQUEST_TYPES)
    problem_category = models.CharField(max_length=20, choices=PROBLEM_CATEGORIES, default="other")
    problem_description = models.TextField()
    priority = models.CharField(max_length=8, choices=PRIORITIES, default="normal")
    preferred_date = models.DateField(null=True, blank=True)
    service_address = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS, default="new", db_index=True)
    coverage = models.CharField(max_length=15, choices=COVERAGE, default="pending")
    coverage_note = models.CharField(max_length=300, blank=True)
    coverage_decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    source = models.CharField(max_length=10, default="customer")   # customer / admin / system
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    request_date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.request_number


class RequestStatusHistory(models.Model):
    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class ServiceJob(models.Model):
    STATUS = [("assigned", "Assigned"), ("accepted", "Accepted"), ("in_progress", "In Progress"), ("on_hold", "On Hold"), ("waiting_spare_parts", "Waiting for Spare Parts"),
              ("waiting_customer", "Waiting for Customer"), ("submitted_for_review", "Submitted for Review"), ("completed", "Completed"),
              ("rejected_for_rework", "Rejected for Rework"), ("cancelled", "Cancelled")]
    ACTIVE = ("assigned", "accepted", "in_progress", "on_hold", "waiting_spare_parts", "waiting_customer", "submitted_for_review", "rejected_for_rework")
    job_number = models.CharField(max_length=24, unique=True)
    job_type = models.CharField(max_length=24, choices=JOB_TYPES)
    service_request = models.ForeignKey(ServiceRequest, null=True, blank=True, on_delete=models.PROTECT, related_name="jobs")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="service_jobs")
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="service_jobs")
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="service_jobs")
    scheduled_date = models.DateField(db_index=True)
    scheduled_time = models.TimeField(null=True, blank=True)
    service_address = models.TextField()
    priority = models.CharField(max_length=8, choices=PRIORITIES, default="normal")
    description = models.TextField(blank=True)
    status = models.CharField(max_length=22, choices=STATUS, default="assigned", db_index=True)
    coverage = models.CharField(max_length=15, choices=ServiceRequest.COVERAGE, default="paid")
    reschedule_count = models.PositiveSmallIntegerField(default=0)
    # technician work record
    inspection_notes = models.TextField(blank=True)
    diagnosis = models.TextField(blank=True)
    work_performed = models.TextField(blank=True)
    service_notes = models.TextField(blank=True)
    completion_remarks = models.TextField(blank=True)
    confirmation_mode = models.CharField(max_length=15, blank=True)   # confirmed / not_available
    confirmation_name = models.CharField(max_length=120, blank=True)
    confirmation_note = models.CharField(max_length=300, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["technician", "status"])]

    @property
    def is_active(self):
        return self.status in self.ACTIVE

    def __str__(self):
        return self.job_number


class JobAssignment(models.Model):
    job = models.ForeignKey(ServiceJob, on_delete=models.CASCADE, related_name="assignments")
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    assigned_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-assigned_at", "-id"]


class JobStatusHistory(models.Model):
    job = models.ForeignKey(ServiceJob, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=22, blank=True)
    to_status = models.CharField(max_length=22)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class JobServiceItem(models.Model):
    job = models.ForeignKey(ServiceJob, on_delete=models.CASCADE, related_name="service_items")
    service = models.ForeignKey(ServiceMaster, on_delete=models.PROTECT, related_name="+")
    standard_charge = models.DecimalField(max_digits=10, decimal_places=2, default=0)   # snapshot at time of recording

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "service"], name="uq_jobservice_job_service")]


class JobSparePart(models.Model):
    STATUS = [("selected", "Selected"), ("reserved", "Reserved"), ("issued", "Issued")]
    job = models.ForeignKey(ServiceJob, on_delete=models.CASCADE, related_name="spare_parts")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    replaced_component = models.CharField(max_length=100, blank=True)   # e.g. "RO Membrane" (maps to component master on Day 6)
    status = models.CharField(max_length=10, choices=STATUS, default="selected")
    reservation = models.OneToOneField(StockReservation, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    stock_txn = models.OneToOneField(StockTransaction, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "product"], name="uq_jobpart_job_product"),
                       models.CheckConstraint(condition=Q(quantity__gt=0), name="ck_jobpart_qty_pos")]


class ServiceImage(models.Model):
    """Problem photos (request) and before/after photos (job). Stored outside public media; served only via a permission-checked view."""
    KINDS = [("problem", "Problem"), ("before", "Before"), ("after", "After")]
    service_request = models.ForeignKey(ServiceRequest, null=True, blank=True, on_delete=models.CASCADE, related_name="images")
    job = models.ForeignKey(ServiceJob, null=True, blank=True, on_delete=models.CASCADE, related_name="images")
    kind = models.CharField(max_length=8, choices=KINDS)
    file = models.FileField(upload_to=image_path, storage=private_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [models.CheckConstraint(condition=Q(service_request__isnull=False) | Q(job__isnull=False), name="ck_image_parent")]


class ServiceCompletionReport(models.Model):
    """Immutable snapshot generated when the owner approves a job (PDF §14.6)."""
    report_number = models.CharField(max_length=24, unique=True)
    job = models.OneToOneField(ServiceJob, on_delete=models.PROTECT, related_name="report")
    data = models.JSONField()
    generated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def save(self, *a, **kw):
        if not self._state.adding:
            raise PermissionError("Completion reports are immutable.")
        super().save(*a, **kw)

    def delete(self, *a, **kw):
        raise PermissionError("Completion reports cannot be deleted.")
