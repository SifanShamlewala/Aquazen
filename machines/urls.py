from django.urls import path
from . import views
app_name = "machines"
urlpatterns = [
    path("", views.unit_list, name="unit_list"),
    path("new/", views.unit_create, name="unit_create"),
    path("<int:pk>/", views.unit_detail, name="unit_detail"),
    path("<int:pk>/edit/", views.unit_edit, name="unit_edit"),
    path("<int:pk>/status/", views.unit_status, name="unit_status"),
    path("<int:pk>/transfer/", views.unit_transfer, name="unit_transfer"),
    path("<int:pk>/verify/", views.unit_verify, name="unit_verify"),
]
