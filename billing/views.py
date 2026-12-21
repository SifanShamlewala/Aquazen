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
                  "credit_notes": inv.credit_notes.all(), "methods": [m for m in Payment.METHODS if m[0] != "mock_gateway"], "today": timezone.localdate().isoformat()})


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
            svc.notify_payment(pay)
        except svc.BillingError as e:
            errs.append(str(e))
    for e in errs:
        messages.error(request, e)
    return redirect("billing:invoice_detail", pk=pk)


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


# ================================================================== service bills, credit notes, cancellation
from decimal import Decimal  # noqa: E402

from django.db.models import Sum  # noqa: E402

from service.models import ServiceJob  # noqa: E402


@owner_required
def service_invoice_new(request):
    job = get_object_or_404(ServiceJob.objects.select_related("customer", "ro_unit", "service_request"), pk=request.GET.get("job") or request.POST.get("job") or 0)
    existing = job.invoices.exclude(status="cancelled").first()
    if existing:
        messages.info(request, f"A service bill ({existing.invoice_number}) already exists for this job.")
        return redirect("billing:invoice_detail", pk=existing.pk)
    errors, lines = [], svc.service_bill_lines(job)
    if request.method == "POST":
        p = request.POST
        overrides, discounts = {}, {}
        for ln in lines:
            price = parse_decimal(p.get(f"price__{ln['key']}") or str(ln["unit_price"]), f"{ln['description']} price", errors, min_=Decimal(0))
            disc = parse_decimal(p.get(f"disc__{ln['key']}") or "0", f"{ln['description']} discount", errors, min_=Decimal(0))
            if price is not None:
                overrides[ln["key"]] = price
            if disc is not None:
                discounts[ln["key"]] = disc
            ln["unit_price_form"], ln["disc_form"] = p.get(f"price__{ln['key']}"), p.get(f"disc__{ln['key']}")
        extra = parse_decimal(p.get("extra_amount") or "0", "Additional charge", errors, min_=Decimal(0))
        if not errors:
            try:
                inv = svc.create_service_invoice(job.pk, overrides=overrides, discounts=discounts, extra_description=v.clean_str(p.get("extra_description")), extra_amount=extra,
                                                 reason=v.clean_str(p.get("reason")), user=request.user)
                svc.notify_invoice_generated(inv)
                messages.success(request, f"Service bill {inv.invoice_number} generated" + (" (warranty – zero charge)." if inv.grand_total == 0 else "."))
                return redirect("billing:invoice_detail", pk=inv.pk)
            except svc.BillingError as e:
                errors.append(str(e))
    return render(request, "billing/service_invoice_form.html", {"job": job, "lines": lines, "errors": errors, "form": request.POST, "warranty": job.coverage == "warranty"})


@owner_required
@require_POST
def invoice_credit(request, pk):
    errs = []
    amount = parse_decimal(request.POST.get("amount"), "Credit amount", errs, positive=True)
    try:
        if errs:
            raise svc.BillingError(errs[0])
        cn = svc.issue_credit_note(pk, amount, v.clean_str(request.POST.get("reason")), user=request.user)
        messages.success(request, f"Credit note {cn.credit_note_number} issued for ₹{cn.amount:,.2f}.")
    except svc.BillingError as e:
        messages.error(request, str(e))
    return redirect("billing:invoice_detail", pk=pk)


@owner_required
@require_POST
def invoice_cancel(request, pk):
    try:
        inv = svc.cancel_invoice(pk, v.clean_str(request.POST.get("reason")), user=request.user)
        messages.success(request, f"{inv.invoice_number} cancelled. The job can now be billed again.")
    except svc.BillingError as e:
        messages.error(request, str(e))
    return redirect("billing:invoice_detail", pk=pk)


# ================================================================== payments (§18)
@owner_required
def payment_list(request):
    listing = build_listing(
        request, Payment.objects.select_related("invoice", "customer"), per_page=15, date_field="payment_date",
        search_fields=("payment_number", "invoice__invoice_number", "transaction_reference", "customer__name", "customer__customer_id", "receipt_number"),
        sort_map={"number": "payment_number", "date": "payment_date", "customer": "customer__name", "amount": "amount", "status": "status", "method": "method"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": Payment.STATUS}, {"name": "method", "label": "Method", "field": "method", "choices": Payment.METHODS},
                 {"name": "customer", "label": "Customer", "field": "customer_id", "choices": [(c.pk, c.name) for c in Customer.objects.order_by("name")]}])
    totals = Payment.objects.filter(status="success").aggregate(t=Sum("amount"))["t"] or 0
    return render(request, "billing/payment_list.html", {"listing": listing, "collected": totals, "pending": Payment.objects.filter(status="pending").count()})


@owner_required
def payment_detail(request, pk):
    pay = get_object_or_404(Payment.objects.select_related("invoice", "customer", "created_by"), pk=pk)
    return render(request, "billing/payment_detail.html", {"pay": pay, "txns": pay.transactions.all()})


@owner_required
@require_POST
def payment_resolve(request, pk):
    try:
        pay = svc.resolve_pending_payment(pk, request.POST.get("outcome", ""), user=request.user)
        svc.notify_payment(pay)
        messages.success(request, f"Payment {pay.payment_number} marked {pay.get_status_display().lower()}.")
    except svc.BillingError as e:
        messages.error(request, str(e))
    return redirect("billing:payment_detail", pk=pk)


def _payment_access(user, pay):
    return user.is_authenticated and user.is_active and (user.role_code == "owner" or (user.role_code == "customer" and pay.customer.user_id == user.pk))


def receipt_pdf(request, pk):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    pay = get_object_or_404(Payment.objects.select_related("invoice", "customer"), pk=pk)
    if not _payment_access(request.user, pay) or pay.status != "success" or not pay.receipt_number:
        raise Http404
    ctx = svc.receipt_context(pay)
    ctx["biz"] = _ctx(pay.invoice)["biz"]
    ctx["logo_path"] = _ctx(pay.invoice)["logo_path"]
    resp = HttpResponse(render_pdf("billing/receipt_pdf.html", ctx), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{pay.receipt_number}.pdf"'
    return resp


def payment_result(request, pk):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    pay = get_object_or_404(Payment.objects.select_related("invoice", "customer"), pk=pk)
    if not _payment_access(request.user, pay):
        raise Http404
    return render(request, "billing/payment_result.html", {"pay": pay})


def pay_now(request, pk):
    """Customer 'Pay Now' – MockGateway simulation only. No card details are ever requested or stored."""
    from django.contrib.auth.views import redirect_to_login
    from .gateway import SCENARIOS
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    inv = get_object_or_404(Invoice.objects.select_related("customer"), pk=pk)
    if request.user.role_code != "customer" or inv.customer.user_id != request.user.pk:
        raise Http404
    errors = []
    if request.method == "POST":
        amount = parse_decimal(request.POST.get("amount"), "Amount", errors, positive=True)
        if not errors:
            try:
                pay = svc.gateway_payment(pk, amount=amount, scenario=request.POST.get("scenario", ""), token=request.POST.get("token"), user=request.user)
                svc.notify_payment(pay)
                return redirect("billing:payment_result", pk=pay.pk)
            except svc.BillingError as e:
                errors.append(str(e))
    return render(request, "billing/pay_now.html", {"inv": inv, "errors": errors, "scenarios": SCENARIOS, "token": uuid.uuid4().hex, "payable": svc.payable_amount(inv),
                  "pending": inv.payments.filter(status="pending").first(), "open": inv.status in ("issued", "partially_paid", "overdue")})
