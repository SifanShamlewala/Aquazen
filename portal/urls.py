from django.urls import path
from . import views
app_name = "portal"
urlpatterns = [
    path("units/", views.units, name="units"),
    path("units/register/", views.unit_register, name="unit_register"),
    path("units/<int:pk>/", views.unit_detail, name="unit_detail"),
    path("maintenance/", views.maintenance, name="maintenance"),
    path("warranties/", views.warranties, name="warranties"),
    path("book-service/", views.book_service, name="book_service"),
    path("requests/", views.requests_list, name="requests"),
    path("requests/<int:pk>/", views.request_detail, name="request_detail"),
    path("requests/<int:pk>/cancel/", views.request_cancel, name="request_cancel"),
    path("service-history/", views.history, name="history"),
    path("purchases/", views.purchases, name="purchases"),
    path("invoices/", views.invoices, name="invoices"),
    path("invoices/<int:pk>/", views.invoice_detail, name="invoice_detail"),
    path("payments/", views.payments, name="payments"),
]
