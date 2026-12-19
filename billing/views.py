import uuid

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from core.parsing import parse_date_field, parse_decimal
from customers.models import Customer

from . import services as svc
from .models import Invoice, Payment
from .pdf import render_pdf


@owner_required
def invoice_list(request):
    svc.mark_overdue_invoices()
    listing = build_listing(
        request, Invoice.objects.select_related("customer"), per_page=12, date_field="invoice_date",
        search_fields=("invoice_number", "customer__name", "customer__customer_id", "customer__mobile"),
        sort_map={"number": "invoice_number", "date": "invoice_date", "customer": "customer__name", "total": "grand_total", "status": "status", "due": "due_date"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": Invoice.STATUS}, {"name": "type", "label": "Type", "field": "invoice_type", "choices": Invoice.TYPES},
                 {"name": "customer", "label": "Customer", "field": "customer_id", "choices": [(c.pk, f"{c.customer_id} {c.name}") for c in Customer.objects.order_by("name")]}])
    return render(request, "billing/invoice_list.html", {"listing": listing})


@owner_required
def invoice_detail(request, pk):
    inv = get_object_or_404(Invoice.objects.select_related("customer", "created_by"), pk=pk)
    svc.mark_overdue_invoices()
    inv.refresh_from_db()
    return render(request, "billing/invoice_detail.html", {"inv": inv, "items": inv.items.all(), "payments": inv.payments.all(), "token": uuid.uuid4().hex,
                  "methods": [m for m in Payment.METHODS if m[0] != "mock_gateway"], "today": timezone.localdate().isoformat()})


@owner_required
@require_POST
def invoice_payment(request, pk):
    errs, p = [], request.POST
    amount = parse_decimal(p.get("amount"), "Amount", errs, positive=True)
    pdate = parse_date_field(p.get("payment_date"), "Payment date", errs)
    if not errs:
        try:
            pay = svc.record_payment(pk, amount=amount, method=p.get("method", ""), payment_date=pdate, reference=v.clean_str(p.get("reference")),
                                     remarks=v.clean_str(p.get("remarks")), token=p.get("token"), user=request.user)
            messages.success(request, f"Payment {pay.payment_number} of ₹{pay.amount:,.2f} recorded.")
            _notify_payment(pay)
        except svc.BillingError as e:
            errs.append(str(e))
    for e in errs:
        messages.error(request, e)
    return redirect("billing:invoice_detail", pk=pk)


def _notify_payment(pay):
    from notifications.services import notify
    u = pay.customer.user
    if u:
        notify(u, "Payment successful", f"We received ₹{pay.amount:,.2f} against invoice {pay.invoice.invoice_number}. Payment no. {pay.payment_number}.", notif_type="payment",
               module="billing", record_id=pay.pk, record_ref=pay.payment_number, dedupe_key=f"payment_success:{pay.pk}")


def _invoice_for(request, pk):
    inv = get_object_or_404(Invoice.objects.select_related("customer"), pk=pk)
    if not svc.can_access_invoice(request.user, inv):
        raise Http404  # no information leak about other customers' invoices
    return inv


def _ctx(inv):
    from core.models import BusinessProfile
    biz = BusinessProfile.get()
    logo = None
    try:
        logo = biz.logo.path if biz.logo else None
    except Exception:  # noqa: BLE001
        logo = None
    return {"inv": inv, "items": inv.items.all(), "payments": inv.payments.filter(status="success"), "biz": biz, "logo_path": logo}


def invoice_pdf(request, pk):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    inv = _invoice_for(request, pk)
    data = render_pdf("billing/invoice_pdf.html", _ctx(inv))
    resp = HttpResponse(data, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{inv.invoice_number}.pdf"'
    return resp


def invoice_print(request, pk):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    inv = _invoice_for(request, pk)
    return render(request, "billing/invoice_print.html", _ctx(inv))
