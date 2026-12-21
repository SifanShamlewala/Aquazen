from django.urls import path
from . import views
app_name = "billing"
urlpatterns = [
    path("invoices/", views.invoice_list, name="invoice_list"),
    path("invoices/<int:pk>/", views.invoice_detail, name="invoice_detail"),
    path("invoices/<int:pk>/pay/", views.invoice_payment, name="invoice_payment"),
    path("invoices/<int:pk>/pdf/", views.invoice_pdf, name="invoice_pdf"),
    path("invoices/<int:pk>/print/", views.invoice_print, name="invoice_print"),
    path("invoices/<int:pk>/credit/", views.invoice_credit, name="invoice_credit"),
    path("invoices/<int:pk>/cancel/", views.invoice_cancel, name="invoice_cancel"),
    path("invoices/<int:pk>/pay-now/", views.pay_now, name="pay_now"),
    path("service-bill/new/", views.service_invoice_new, name="service_invoice_new"),
    path("payments/", views.payment_list, name="payment_list"),
    path("payments/<int:pk>/", views.payment_detail, name="payment_detail"),
    path("payments/<int:pk>/resolve/", views.payment_resolve, name="payment_resolve"),
    path("payments/<int:pk>/result/", views.payment_result, name="payment_result"),
    path("payments/<int:pk>/receipt/", views.receipt_pdf, name="receipt_pdf"),
]
