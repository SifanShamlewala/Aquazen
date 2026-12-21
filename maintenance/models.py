from django.conf import settings
from django.db import models
from django.db.models import Q

from machines.models import ROUnit, Warranty
from masters.models import Product, ROModel


class ComponentType(models.Model):
    """Filter / component master (PDF §15.1)."""
    name = models.CharField(max_length=100, unique=True)
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT, related_name="+")   # default replacement product
    standard_interval_days = models.PositiveIntegerField(default=180)
    recommended_usage_days = models.PositiveIntegerField(null=True, blank=True)
    warranty_months = models.PositiveIntegerField(default=0)      # >0: a component warranty is created on replacement
    applicable_models = models.ManyToManyField(ROModel, blank=True, related_name="component_types")   # empty = all models
    description = models.CharField(max_length=250, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.CheckConstraint(condition=Q(standard_interval_days__gt=0), name="ck_comptype_interval")]

    def __str__(self):
        return self.name


class ModelComponentInterval(models.Model):
    """Replacement interval for one component on one RO model (overrides the component's standard interval)."""
    ro_model = models.ForeignKey(ROModel, on_delete=models.CASCADE, related_name="component_intervals")
    component_type = models.ForeignKey(ComponentType, on_delete=models.CASCADE, related_name="model_intervals")
    interval_days = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["ro_model", "component_type"], name="uq_model_component_interval"),
                       models.CheckConstraint(condition=Q(interval_days__gt=0), name="ck_modelinterval_pos")]


class ROUnitComponent(models.Model):
    """The component currently installed on a machine (PDF §15.2). History lives in ComponentReplacementHistory."""
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="components")
    component_type = models.ForeignKey(ComponentType, on_delete=models.PROTECT, related_name="unit_components")
    installed_product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    installation_date = models.DateField()
    last_replacement_date = models.DateField()
    interval_days = models.PositiveIntegerField()                 # effective interval in use
    interval_override_days = models.PositiveIntegerField(null=True, blank=True)   # admin override for THIS machine
    next_replacement_date = models.DateField(db_index=True)
    last_technician = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    warranty_end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=[("active", "Active"), ("removed", "Removed")], default="active")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["ro_unit", "component_type"], name="uq_unit_component")]


class ComponentReplacementHistory(models.Model):
    """Never deleted; every replacement adds a row (PDF §15.4)."""
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="replacements")
    unit_component = models.ForeignKey(ROUnitComponent, on_delete=models.PROTECT, related_name="history")
    component_type = models.ForeignKey(ComponentType, on_delete=models.PROTECT, related_name="+")
    replacement_date = models.DateField()
    previous_replacement_date = models.DateField(null=True, blank=True)
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    service_job = models.ForeignKey("service.ServiceJob", null=True, blank=True, on_delete=models.PROTECT, related_name="replacements")
    stock_txn = models.ForeignKey("inventory.StockTransaction", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    next_replacement_date = models.DateField()
    notes = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-replacement_date", "-id"]


class MaintenanceSchedule(models.Model):
    STATUS = [("scheduled", "Scheduled"), ("completed", "Completed"), ("cancelled", "Cancelled")]
    SOURCES = [("installation", "Installation"), ("replacement", "Replacement"), ("manual", "Manual")]
    maintenance_number = models.CharField(max_length=24, unique=True)
    ro_unit = models.ForeignKey(ROUnit, on_delete=models.PROTECT, related_name="maintenance_schedules")
    unit_component = models.ForeignKey(ROUnitComponent, on_delete=models.PROTECT, related_name="schedules")
    component_type = models.ForeignKey(ComponentType, on_delete=models.PROTECT, related_name="+")
    due_date = models.DateField(db_index=True)
    status = models.CharField(max_length=10, choices=STATUS, default="scheduled", db_index=True)
    source = models.CharField(max_length=12, choices=SOURCES, default="replacement")
    completed_job = models.ForeignKey("service.ServiceJob", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "id"]
        constraints = [models.UniqueConstraint(fields=["unit_component"], condition=Q(status="scheduled"), name="uq_one_open_schedule_per_component")]


class MaintenanceReminder(models.Model):
    """One row per (schedule, stage): the unique constraint is what prevents duplicate reminders (PDF §20.4)."""
    schedule = models.ForeignKey(MaintenanceSchedule, on_delete=models.CASCADE, related_name="reminders")
    stage = models.CharField(max_length=10)      # d30 d15 d7 d0 (before/at due) · o3 o14 (overdue)
    notified = models.BooleanField(default=True)  # False = stage passed while the scheduler was not running (recorded, not re-sent)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["schedule", "stage"], name="uq_maint_reminder_stage")]


class WarrantyReminder(models.Model):
    warranty = models.ForeignKey(Warranty, on_delete=models.CASCADE, related_name="reminders")
    stage = models.PositiveSmallIntegerField()   # days before expiry (0 = on expiry date)
    notified = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["warranty", "stage"], name="uq_warranty_reminder_stage")]
