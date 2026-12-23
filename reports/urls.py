from django.urls import path
from . import views
app_name = "reports"
urlpatterns = [
    path("", views.index, name="index"),
    path("<slug:key>/", views.run, name="run"),
    path("<slug:key>/export/<str:fmt>/", views.export, name="export"),
]
