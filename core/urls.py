from django.urls import path
from . import public_views, views
app_name = "core"
urlpatterns = [
    path("admin/", views.admin_dashboard, name="admin_dashboard"),
    path("technician/", views.technician_dashboard, name="technician_dashboard"),
    path("customer/", views.customer_dashboard, name="customer_dashboard"),
    path("search/", views.search, name="search"),
    path("settings/", views.business_settings, name="settings"),
    path("settings/test-email/", views.test_email, name="test_email"),
    path("enquiries/", public_views.enquiry_list, name="enquiry_list"),
    path("enquiries/<int:pk>/toggle/", public_views.enquiry_toggle, name="enquiry_toggle"),
]
