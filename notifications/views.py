from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.decorators import owner_required
from core.listing import build_listing

from .models import Notification


@login_required
def notification_list(request):
    qs = Notification.objects.filter(user=request.user)
    listing = build_listing(
        request, qs, per_page=15, default_sort="-created_at", date_field="created_at", date_is_datetime=True,
        search_fields=("title", "message", "related_ref"),
        sort_map={"time": "created_at", "title": "title", "type": "notif_type"},
        filters=[{"name": "read", "label": "Status", "field": "is_read", "cast": lambda v: v == "1", "choices": [("0", "Unread"), ("1", "Read")]}])
    return render(request, "notifications/list.html", {"listing": listing})


@login_required
@require_POST
def mark_read(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)  # only own notifications
    n.is_read = True
    n.save(update_fields=["is_read"])
    return redirect(request.POST.get("next") or "notifications:list")


@login_required
@require_POST
def mark_all_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    messages.success(request, "All notifications marked as read.")
    return redirect("notifications:list")
