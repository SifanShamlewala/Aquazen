from django.urls import path
from . import views
app_name = "inventory"
urlpatterns = [
    path("", views.inventory_dashboard, name="inventory_dashboard"),
    path("ledger/", views.ledger, name="ledger"),
    path("purchases/", views.purchase_list, name="purchase_list"),
    path("purchases/new/", views.purchase_create, name="purchase_create"),
    path("purchases/<int:pk>/", views.purchase_detail, name="purchase_detail"),
    path("purchases/<int:pk>/edit/", views.purchase_edit, name="purchase_edit"),
    path("purchases/<int:pk>/confirm/", views.purchase_confirm, name="purchase_confirm"),
    path("purchases/<int:pk>/cancel/", views.purchase_cancel, name="purchase_cancel"),
    path("purchases/<int:pk>/pay/", views.purchase_payment, name="purchase_payment"),
    path("purchases/<int:pk>/return/", views.purchase_return, name="purchase_return"),
    path("adjustments/", views.adjustment_list, name="adjustment_list"),
    path("adjustments/new/", views.adjustment_create, name="adjustment_create"),
    path("adjustments/<int:pk>/", views.adjustment_detail, name="adjustment_detail"),
]
