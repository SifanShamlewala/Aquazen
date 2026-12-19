import uuid
from decimal import Decimal

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from core.models import BusinessProfile
from core.parsing import parse_date_field, parse_decimal
from customers.models import Customer
from machines.models import ROUnit
from masters.models import Product

from . import services as svc
from .models import Sale

MAX_ROWS = 40
BLANK = {"product": "", "quantity": "", "discount": "0", "serials": ""}


@owner_required
def sale_list(request):
    listing = build_listing(
        request, Sale.objects.select_related("customer", "invoice"), per_page=12, date_field="sale_date",
        search_fields=("sale_number", "customer__name", "customer__customer_id", "customer__mobile", "invoice__invoice_number"),
        sort_map={"number": "sale_number", "date": "sale_date", "customer": "customer__name", "total": "grand_total", "status": "status"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": Sale.STATUS},
                 {"name": "payment", "label": "Payment", "field": "invoice__status", "choices": [("issued", "Unpaid"), ("partially_paid", "Partially Paid"), ("paid", "Paid"), ("overdue", "Overdue")]},
                 {"name": "customer", "label": "Customer", "field": "customer_id", "choices": [(c.pk, f"{c.customer_id} {c.name}") for c in Customer.objects.order_by("name")]}])
    return render(request, "sales/sale_list.html", {"listing": listing})


def _parse_items(post):
    rows, items, errs = [], [], []
    pids, qtys, discs, serials = (post.getlist(k) for k in ("product", "quantity", "discount", "serials"))
    for i in range(min(len(pids), MAX_ROWS)):
        row = {"product": pids[i], "quantity": qtys[i] if i < len(qtys) else "", "discount": (discs[i] if i < len(discs) else "") or "0", "serials": serials[i] if i < len(serials) else ""}
        rows.append(row)
        if not pids[i] and not row["quantity"]:
            continue
        e = []
        prod = Product.objects.filter(pk=pids[i], is_active=True).first() if pids[i].isdigit() else None
        if not prod:
            e.append("choose a product")
        qty = parse_decimal(row["quantity"], "Quantity", e, positive=True, max_=10**6)
        disc = parse_decimal(row["discount"], "Discount", e, min_=Decimal(0))
        if e:
            errs.append(f"Row {i + 1}: " + "; ".join(e))
        else:
            items.append({"product": prod, "quantity": qty, "discount": disc, "serials": svc.split_serials(row["serials"])})
    return rows, items, errs


def _form(request, sale=None):
    errors, rows, form = [], [], {}
    if request.method == "POST":
        p = form = request.POST
        rows, items, errors = _parse_items(p)
        customer = Customer.objects.filter(pk=p.get("customer"), status="active").first() if (p.get("customer") or "").isdigit() else None
        if not customer:
            errors.insert(0, "Select an active customer.")
        sdate = parse_date_field(p.get("sale_date"), "Sale date", errors)
        inst = parse_decimal(p.get("installation_charges") or "0", "Installation charges", errors, min_=Decimal(0))
        deliv = parse_decimal(p.get("delivery_charges") or "0", "Delivery charges", errors, min_=Decimal(0))
        if not items and not errors:
            errors.append("Add at least one product.")
        if not errors:
            try:
                s = svc.save_sale(sale=sale, customer=customer, sale_date=sdate, items=items, installation_charges=inst, delivery_charges=deliv,
                                  include_installation=p.get("include_installation") == "on", installation_address=v.clean_str(p.get("installation_address")),
                                  remarks=v.clean_str(p.get("remarks")), user=request.user)
                messages.success(request, f"Sale {s.sale_number} saved as draft.")
                return redirect("sales:sale_detail", pk=s.pk)
            except svc.ERRORS as e:
                errors.append(str(e))
    elif sale:
        form = {"customer": sale.customer_id, "sale_date": sale.sale_date.isoformat(), "installation_charges": f"{sale.installation_charges:.2f}", "delivery_charges": f"{sale.delivery_charges:.2f}",
                "include_installation": "on" if sale.include_installation else "", "installation_address": sale.installation_address, "remarks": sale.remarks}
        rows = [{"product": str(i.product_id), "quantity": f"{i.quantity:g}", "discount": f"{i.discount:.2f}", "serials": ", ".join(i.serial_list)} for i in sale.items.all()]
    else:
        form = {"sale_date": timezone.localdate().isoformat(), "installation_charges": "0", "delivery_charges": "0"}
    if not rows:
        rows = [dict(BLANK)]
    biz = BusinessProfile.get()
    return render(request, "sales/sale_form.html", {"form": form, "errors": errors, "rows": rows, "sale": sale, "blank": BLANK, "charge_rate": biz.default_tax_rate,
                  "customers": Customer.objects.filter(status="active").order_by("name"), "products": Product.objects.filter(is_active=True).select_related("unit").order_by("product_type", "code"),
                  "today": timezone.localdate().isoformat()})


@owner_required
def sale_create(request):
    return _form(request)


@owner_required
def sale_edit(request, pk):
    s = get_object_or_404(Sale, pk=pk)
    if s.status != "draft":
        messages.error(request, "Only draft sales can be edited.")
        return redirect("sales:sale_detail", pk=pk)
    return _form(request, s)


@owner_required
def sale_detail(request, pk):
    s = get_object_or_404(Sale.objects.select_related("customer", "invoice", "created_by"), pk=pk)
    ctx = {"s": s, "items": s.items.select_related("product__unit"), "units": ROUnit.objects.filter(purchase_invoice=s.invoice) if s.invoice_id else [],
           "payments": s.invoice.payments.all() if s.invoice_id else [], "token": uuid.uuid4().hex, "today": timezone.localdate().isoformat(),
           "methods": [("cash", "Cash"), ("upi", "UPI (simulated)"), ("card", "Card (simulated)"), ("net_banking", "Net Banking (simulated)")]}
    return render(request, "sales/sale_detail.html", ctx)


@owner_required
@require_POST
def sale_confirm(request, pk):
    errs, p = [], request.POST
    amount = parse_decimal(p.get("payment_amount") or "0", "Payment amount", errs, min_=Decimal(0))
    if not errs:
        try:
            sale, inv, units = svc.confirm_sale(pk, user=request.user, payment_amount=amount, payment_method=p.get("payment_method", ""), reference=v.clean_str(p.get("reference")),
                                                token=p.get("token"))
            messages.success(request, f"Sale {sale.sale_number} confirmed. Invoice {inv.invoice_number} generated; stock updated; {len(units)} machine(s) registered.")
        except svc.ERRORS as e:
            errs.append(str(e))
    for e in errs:
        messages.error(request, e)
    return redirect("sales:sale_detail", pk=pk)


@owner_required
@require_POST
def sale_cancel(request, pk):
    try:
        svc.cancel_sale(pk, request.user)
        messages.success(request, "Draft sale cancelled.")
    except svc.ERRORS as e:
        messages.error(request, str(e))
    return redirect("sales:sale_detail", pk=pk)
