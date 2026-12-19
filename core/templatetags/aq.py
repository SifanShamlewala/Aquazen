from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

GREEN = {"active", "paid", "completed", "success", "sent", "approved", "in stock", "accepted", "handled", "ok"}
AMBER = {"pending", "partially paid", "waiting", "under review", "expiring soon", "draft", "new", "in progress", "on hold", "low stock", "open", "failed_retry", "assigned", "issued"}
RED = {"inactive", "cancelled", "rejected", "failed", "expired", "overdue", "deactivated", "voided", "locked", "gave_up", "out of stock"}


@register.filter
def status_badge(value):
    text = str(value or "")
    key = text.lower().replace("_", " ")
    cls = "bg-success" if key in GREEN else "bg-danger" if key in RED else "bg-warning text-dark" if (key in AMBER or key.startswith("waiting")) else "bg-secondary"
    return format_html('<span class="badge {}">{}</span>', cls, text.replace("_", " ").title())


@register.filter
def inr(value):
    try:
        return "₹{:,.2f}".format(float(value))
    except (TypeError, ValueError):
        return "₹0.00"


@register.simple_tag(takes_context=True)
def sort_th(context, key, label):
    listing, request = context["listing"], context["request"]
    params = request.GET.copy()
    params.pop("page", None)
    params["sort"] = key
    params["dir"] = "desc" if (listing.sort == key and listing.dir == "asc") else "asc"
    icon = ""
    if listing.sort == key:
        icon = ' <i class="bi bi-caret-up-fill"></i>' if listing.dir == "asc" else ' <i class="bi bi-caret-down-fill"></i>'
    return format_html('<th><a class="text-decoration-none text-reset" href="?{}">{}{}</a></th>', params.urlencode(), label, mark_safe(icon))


@register.simple_tag(takes_context=True)
def page_url(context, number):
    params = context["request"].GET.copy()
    params["page"] = number
    return "?" + params.urlencode()


@register.filter
def rs(value):
    """PDF-safe money (standard PDF fonts have no rupee glyph)."""
    try:
        return "Rs. {:,.2f}".format(float(value))
    except (TypeError, ValueError):
        return "Rs. 0.00"
