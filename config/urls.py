from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from core import public_views

handler403 = "core.views.error_403"
handler404 = "core.views.error_404"
handler500 = "core.views.error_500"

urlpatterns = [
    path("", public_views.home, name="home"),
    path("about/", public_views.about, name="about"),
    path("services/", public_views.services, name="services"),
    path("how-it-works/", public_views.how_it_works, name="how_it_works"),
    path("contact/", public_views.contact, name="contact"),
    path("app/", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("audit/", include("audit.urls")),
    path("masters/", include("masters.urls")),
    path("customers/", include("customers.urls")),
    path("inventory/", include("inventory.urls")),
    path("billing/", include("billing.urls")),
    path("machines/", include("machines.urls")),
    path("sales/", include("sales.urls")),
    path("service/", include("service.urls")),
    path("maintenance/", include("maintenance.urls")),
    path("portal/", include("portal.urls")),
    path("reports/", include("reports.urls")),
    path("notifications/", include("notifications.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
