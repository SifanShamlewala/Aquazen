from django.apps import AppConfig


class MaintenanceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "maintenance"

    def ready(self):
        from machines.signals import unit_activated
        from service.services import job_completed
        from . import services
        unit_activated.connect(services.on_unit_activated, dispatch_uid="maintenance.on_unit_activated")
        job_completed.connect(services.on_job_completed, dispatch_uid="maintenance.on_job_completed")
