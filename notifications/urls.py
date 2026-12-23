from django.urls import path
from . import views
app_name = "notifications"
urlpatterns = [
    path("", views.notification_list, name="list"),
    path("<int:pk>/read/", views.mark_read, name="mark_read"),
    path("read-all/", views.mark_all_read, name="mark_all_read"),
    path("manage/", views.manage, name="manage"),
    path("email-log/", views.email_log, name="email_log"),
    path("email-log/<int:pk>/retry/", views.email_retry, name="email_retry"),
    path("email-log/retry-due/", views.email_retry_due, name="email_retry_due"),
    path("templates/", views.template_list, name="templates"),
    path("templates/<slug:key>/", views.template_edit, name="template_edit"),
    path("templates/<slug:key>/reset/", views.template_reset, name="template_reset"),
]
