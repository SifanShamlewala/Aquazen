from django.urls import path
from . import views
app_name = "maintenance"
urlpatterns = [
    path("components/", views.component_list, name="component_list"),
    path("components/new/", views.component_create, name="component_create"),
    path("components/<int:pk>/", views.component_detail, name="component_detail"),
    path("components/<int:pk>/edit/", views.component_edit, name="component_edit"),
    path("components/<int:pk>/toggle/", views.component_toggle, name="component_toggle"),
    path("components/<int:pk>/interval/", views.component_interval, name="component_interval"),
    path("units/<int:unit_pk>/components/add/", views.unit_component_add, name="unit_component_add"),
    path("unit-components/<int:pk>/override/", views.unit_component_override, name="unit_component_override"),
    path("schedules/", views.schedule_list, name="schedule_list"),
    path("schedules/<int:pk>/", views.schedule_detail, name="schedule_detail"),
    path("schedules/<int:pk>/reschedule/", views.schedule_reschedule, name="schedule_reschedule"),
    path("schedules/<int:pk>/cancel/", views.schedule_cancel, name="schedule_cancel"),
    path("run-reminders/", views.run_reminders, name="run_reminders"),
    path("warranties/", views.warranty_list, name="warranty_list"),
    path("warranties/new/", views.warranty_create, name="warranty_create"),
    path("warranties/<int:pk>/", views.warranty_detail, name="warranty_detail"),
    path("warranties/<int:pk>/edit/", views.warranty_edit, name="warranty_edit"),
    path("warranties/<int:pk>/void/", views.warranty_void, name="warranty_void"),
]
