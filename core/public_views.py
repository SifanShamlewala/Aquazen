from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit import services as audit
from masters.models import ServiceMaster
from notifications.services import notify_owners

from . import validators as v
from .decorators import owner_required
from .listing import build_listing
from .models import ContactEnquiry


STEPS = [('1', 'Register or log in', 'Create your customer account in a minute.'), ('2', 'Register a unit or request service', 'Add your RO machine or submit a repair/maintenance request.'), ('3', 'Owner reviews', 'We review and approve your request.'), ('4', 'Technician assigned', 'A trained technician is assigned and you are notified.'), ('5', 'Technician visits', 'The technician visits at the scheduled time.'), ('6', 'Work performed', 'Inspection, repair or replacement is carried out.'), ('7', 'Service recorded', 'Details and spare parts used are recorded.'), ('8', 'Bill generated', 'We verify the job and generate your bill.'), ('9', 'Invoice & payment', 'You receive the invoice and payment notification.'), ('10', 'Next reminder scheduled', 'We schedule your next maintenance reminder.')]


def _services():
    return ServiceMaster.objects.filter(is_active=True, show_on_website=True).order_by("name")


def home(request):
    return render(request, "public/home.html", {"services": _services()[:8], "steps": STEPS[:6]})


def about(request):
    return render(request, "public/about.html")


def services(request):
    return render(request, "public/services.html", {"services": _services()})


def how_it_works(request):
    return render(request, "public/how_it_works.html", {"steps": STEPS})


def contact(request):
    errors, form = {}, {}
    if request.method == "POST":
        p = form = request.POST
        f = {k: v.clean_str(p.get(k)) for k in ("name", "email", "mobile", "subject", "message")}
        ip = audit.client_ip(request) or "x"
        key = f"enquiry:{ip}"
        if p.get("website"):  # honeypot
            return redirect("contact")
        errors = {"name": v.required_error(f["name"], "Name"), "email": v.email_error(f["email"]), "mobile": v.mobile_error(f["mobile"], required=False),
                  "subject": v.required_error(f["subject"], "Subject"), "message": v.required_error(f["message"], "Message")}
        if len(f["message"]) > 2000:
            errors["message"] = "Message is too long (max 2000 characters)."
        errors = {k: e for k, e in errors.items() if e}
        if not errors and cache.get(key, 0) >= 5:
            messages.error(request, "Too many enquiries from your network. Please try again later.")
        elif not errors:
            cache.set(key, cache.get(key, 0) + 1, 3600)
            e = ContactEnquiry.objects.create(**f)
            notify_owners("New contact enquiry", f"{e.name} ({e.email}): {e.subject}", notif_type="enquiry", module="core", record_id=e.pk, email=False)
            messages.success(request, "Thank you! Your enquiry has been sent. We will get back to you soon.")
            return redirect("contact")
    return render(request, "public/contact.html", {"form": form, "errors": errors})


@owner_required
def enquiry_list(request):
    listing = build_listing(request, ContactEnquiry.objects.all(), search_fields=("name", "email", "subject", "message", "mobile"), default_sort="-created_at",
                            date_field="created_at", date_is_datetime=True, sort_map={"date": "created_at", "name": "name", "status": "is_handled"},
                            filters=[{"name": "handled", "label": "Status", "field": "is_handled", "cast": lambda x: x == "1", "choices": [("0", "Open"), ("1", "Handled")]}])
    return render(request, "core/enquiry_list.html", {"listing": listing})


@owner_required
@require_POST
def enquiry_toggle(request, pk):
    e = get_object_or_404(ContactEnquiry, pk=pk)
    e.is_handled = not e.is_handled
    e.save(update_fields=["is_handled"])
    audit.log("core", "enquiry_handled" if e.is_handled else "enquiry_reopened", request=request, record_ref=f"ENQ-{e.pk}")
    return redirect(request.POST.get("next") or "core:enquiry_list")
