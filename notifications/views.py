from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit import services as audit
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


# ================================================================== owner: notification management & email templates
from django.shortcuts import render as _render  # noqa: E402,F811
from django.utils import timezone  # noqa: E402

from accounts.models import Role  # noqa: E402
from core import validators as v  # noqa: E402

from . import services  # noqa: E402
from .email_templates import DEFAULTS, SAMPLE, get_template, render_email  # noqa: E402
from .models import EmailDeliveryLog, EmailTemplate  # noqa: E402


@owner_required
def manage(request):
    types = Notification.objects.order_by().values_list("notif_type", flat=True).distinct()
    listing = build_listing(
        request, Notification.objects.select_related("user__profile"), per_page=20, default_sort="-created_at", date_field="created_at", date_is_datetime=True,
        search_fields=("title", "message", "related_ref", "user__username", "user__profile__full_name"),
        sort_map={"time": "created_at", "title": "title", "user": "user__username", "type": "notif_type"},
        filters=[{"name": "type", "label": "Type", "field": "notif_type", "choices": [(t, t.title()) for t in types]},
                 {"name": "delivery", "label": "Delivery", "field": "delivery_status", "choices": [("in_app", "In-app only"), ("sent", "Email sent"), ("failed", "Email failed")]},
                 {"name": "role", "label": "Recipient role", "field": "user__role__code", "choices": list(Role.NAMES.items())},
                 {"name": "read", "label": "Read", "field": "is_read", "cast": lambda x: x == "1", "choices": [("0", "Unread"), ("1", "Read")]}])
    return _render(request, "notifications/manage.html", {"listing": listing})


@owner_required
def email_log(request):
    listing = build_listing(request, EmailDeliveryLog.objects.all(), per_page=20, default_sort="-created_at", date_field="created_at", date_is_datetime=True,
                            search_fields=("to_email", "subject", "last_error"), sort_map={"time": "created_at", "to": "to_email", "status": "status", "attempts": "attempts"},
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": EmailDeliveryLog.STATUS}])
    counts = {k: EmailDeliveryLog.objects.filter(status=k).count() for k, _ in EmailDeliveryLog.STATUS}
    return _render(request, "notifications/email_log.html", {"listing": listing, "counts": counts})


@owner_required
@require_POST
def email_retry(request, pk):
    get_object_or_404(EmailDeliveryLog, pk=pk)
    e = services.retry_entry_now(pk)
    (messages.success if e.status == "sent" else messages.error)(request, "Email delivered." if e.status == "sent" else f"Still failing: {e.last_error or e.status}")
    return redirect("notifications:email_log")


@owner_required
@require_POST
def email_retry_due(request):
    tried, ok = services.retry_failed_emails()
    messages.success(request, f"Retried {tried} email(s); {ok} delivered.")
    return redirect("notifications:email_log")


@owner_required
def template_list(request):
    rows = []
    custom = {t.key: t for t in EmailTemplate.objects.all()}
    for key, (name, subject, body, ph) in DEFAULTS.items():
        subj, _ = get_template(key)
        rows.append({"key": key, "name": name, "subject": subj, "customised": key in custom, "updated": custom[key].updated_at if key in custom else None})
    return _render(request, "notifications/templates.html", {"rows": rows})


@owner_required
def template_edit(request, key):
    if key not in DEFAULTS:
        raise Http404
    name, d_subject, d_body, placeholders = DEFAULTS[key]
    subject, body = get_template(key)
    errors = {}
    if request.method == "POST":
        subject, body = v.clean_str(request.POST.get("subject")), request.POST.get("body", "").strip()
        if not subject:
            errors["subject"] = "Subject is required."
        elif len(subject) > 200:
            errors["subject"] = "Subject is too long."
        if not body:
            errors["body"] = "Message body is required."
        if key == "otp" and "{otp}" not in body:
            errors["body"] = "The OTP template must contain the {otp} placeholder."
        if not errors:
            EmailTemplate.objects.update_or_create(key=key, defaults={"subject": subject, "body": body, "updated_by": request.user})
            audit.log("notifications", "email_template_updated", request=request, record_ref=key)
            messages.success(request, f"'{name}' template saved.")
            return redirect("notifications:template_edit", key=key)
    p_subject, p_body = render_email(key, **SAMPLE) if not errors else (subject, body)
    return _render(request, "notifications/template_edit.html", {"key": key, "name": name, "subject": subject, "body": body, "placeholders": placeholders, "errors": errors,
                   "preview_subject": p_subject, "preview_body": p_body, "customised": EmailTemplate.objects.filter(key=key).exists()})


@owner_required
@require_POST
def template_reset(request, key):
    if key not in DEFAULTS:
        raise Http404
    EmailTemplate.objects.filter(key=key).delete()
    audit.log("notifications", "email_template_reset", request=request, record_ref=key)
    messages.success(request, "Template restored to the default wording.")
    return redirect("notifications:template_edit", key=key)
