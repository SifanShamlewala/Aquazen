from django.urls import path
from . import views
app_name = "core"
urlpatterns = [
    path("admin/", views.admin_dashboard, name="admin_dashboard"),
    path("technician/", views.technician_dashboard, name="technician_dashboard"),
    path("customer/", views.customer_dashboard, name="customer_dashboard"),
    path("settings/", views.business_settings, name="settings"),
    path("settings/test-email/", views.test_email, name="test_email"),
]
