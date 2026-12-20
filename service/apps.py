from django.apps import AppConfig


class ServiceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "service"

    def ready(self):
        from sales.signals import sale_confirmed
        from .services import create_installation_requests
        sale_confirmed.connect(create_installation_requests, dispatch_uid="service.create_installation_requests")
