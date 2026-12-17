from .models import BusinessProfile
from .navigation import build_menu


def app_context(request):
    ctx = {"business": BusinessProfile.get()}
    u = getattr(request, "user", None)
    if u is not None and u.is_authenticated:
        from notifications.models import Notification
        qs = Notification.objects.filter(user=u)
        from accounts.views import role_home
        from django.urls import reverse
        ctx["home_url"] = reverse(role_home(u))
        ctx["nav_groups"] = build_menu(u, request.path)
        ctx["unread_count"] = qs.filter(is_read=False).count()
        ctx["recent_notifications"] = qs.order_by("-created_at")[:6]
    return ctx
