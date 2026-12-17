import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from masters.models import Product, ProductCategory, Supplier

from . import services as svc
from .models import Purchase, StockAdjustment, StockTransaction, SupplierPayment
from .services import StockError

MAX_ROWS = 60
BLANK = {"product": "", "quantity": "", "unit_price": "", "discount": "0", "tax_rate": "", "direction": "out"}


def _dec(raw, label, errs, *, min_=None, positive=False, max_=10**8):
    raw = (raw or "").strip()
    try:
        x = Decimal(raw)
        if not x.is_finite():
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        errs.append(f"{label}: enter a valid number.")
        return None
    if positive and x <= 0:
        errs.append(f"{label}: must be greater than zero.")
    elif min_ is not None and x < min_:
        errs.append(f"{label}: cannot be negative.")
    elif x > max_:
        errs.append(f"{label}: value too large.")
    return x


def _date(raw, label, errs, allow_future=False):
    d = v.parse_date(raw)
    if not d:
        errs.append(f"{label}: enter a valid date.")
    elif not allow_future and d > timezone.localdate():
        errs.append(f"{label}: cannot be in the future.")
    return d


def _product_options():
    return Product.objects.filter(is_active=True).select_related("unit").order_by("code")


def _parse_purchase_items(post):
    rows, items, errs = [], [], []
    pids, qtys, prices, discs, taxes = (post.getlist(k) for k in ("product", "quantity", "unit_price", "discount", "tax_rate"))
    for i in range(min(len(pids), MAX_ROWS)):
        row = {"product": pids[i], "quantity": qtys[i], "unit_price": prices[i], "discount": discs[i] or "0", "tax_rate": taxes[i] or "0"}
        rows.append(row)
        if not pids[i] and not qtys[i] and not prices[i]:
            continue
        n = len(items) + 1
        e = []
        prod = Product.objects.filter(pk=pids[i], is_active=True).first() if pids[i].isdigit() else None
        if not prod:
            e.append("choose a product")
        qty = _dec(qtys[i], "Quantity", e, positive=True, max_=10**7)
        price = _dec(prices[i], "Unit price", e, min_=Decimal(0))
        disc = _dec(row["discount"], "Discount", e, min_=Decimal(0))
        tax = _dec(row["tax_rate"], "Tax rate", e, min_=Decimal(0), max_=100)
        if e:
            errs.append(f"Row {i + 1}: " + "; ".join(e))
        else:
            items.append({"product": prod, "quantity": qty, "unit_price": price, "discount": disc, "tax_rate": tax})
    return rows, items, errs


# ------------------------------------------------------------------ purchases
@owner_required
def purchase_list(request):
    listing = build_listing(
        request, Purchase.objects.select_related("supplier"), per_page=12, date_field="purchase_date",
        search_fields=("purchase_number", "supplier__name", "supplier_invoice_number"),
        sort_map={"number": "purchase_number", "date": "purchase_date", "supplier": "supplier__name", "total": "grand_total", "status": "status", "payment": "payment_status"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": Purchase.STATUS},
                 {"name": "payment", "label": "Payment", "field": "payment_status", "choices": Purchase.PAY},
                 {"name": "supplier", "label": "Supplier", "field": "supplier_id", "choices": [(s.pk, s.name) for s in Supplier.objects.order_by("name")]}])
    return render(request, "inventory/purchase_list.html", {"listing": listing})


def _purchase_form(request, purchase=None):
    errors, rows, form = [], [], {}
    if request.method == "POST":
        p = form = request.POST
        rows, items, errors = _parse_purchase_items(p)
        supplier = Supplier.objects.filter(pk=p.get("supplier"), is_active=True).first() if (p.get("supplier") or "").isdigit() else None
        if not supplier:
            errors.insert(0, "Select an active supplier.")
        pdate = _date(p.get("purchase_date"), "Purchase date", errors)
        if not items and not errors:
            errors.append("Add at least one product.")
        if not errors:
            try:
                pur = svc.save_purchase(purchase=purchase, supplier=supplier, purchase_date=pdate, supplier_invoice_number=v.clean_str(p.get("supplier_invoice_number")),
                                        remarks=v.clean_str(p.get("remarks")), items=items, user=request.user)
                messages.success(request, f"Purchase {pur.purchase_number} saved as draft.")
                return redirect("inventory:purchase_detail", pk=pur.pk)
            except StockError as e:
                errors.append(str(e))
    elif purchase:
        form = {"supplier": purchase.supplier_id, "purchase_date": purchase.purchase_date.isoformat(), "supplier_invoice_number": purchase.supplier_invoice_number, "remarks": purchase.remarks}
        rows = [{"product": str(i.product_id), "quantity": f"{i.quantity:g}", "unit_price": f"{i.unit_price:.2f}", "discount": f"{i.discount:.2f}", "tax_rate": f"{i.tax_rate:g}"} for i in purchase.items.all()]
    else:
        form = {"purchase_date": timezone.localdate().isoformat()}
    if not rows:
        rows = [{"product": "", "quantity": "", "unit_price": "", "discount": "0", "tax_rate": ""}]
    return render(request, "inventory/purchase_form.html", {"blank": BLANK, "form": form, "errors": errors, "rows": rows, "purchase": purchase,
                  "suppliers": Supplier.objects.filter(is_active=True).order_by("name"), "products": _product_options(), "today": timezone.localdate().isoformat()})


@owner_required
def purchase_create(request):
    return _purchase_form(request)


@owner_required
def purchase_edit(request, pk):
    p = get_object_or_404(Purchase, pk=pk)
    if p.status != "draft":
        messages.error(request, "Only draft purchases can be edited. Use a purchase return or stock adjustment to correct a confirmed purchase.")
        return redirect("inventory:purchase_detail", pk=p.pk)
    return _purchase_form(request, p)


@owner_required
def purchase_detail(request, pk):
    p = get_object_or_404(Purchase.objects.select_related("supplier", "created_by"), pk=pk)
    ctx = {"p": p, "items": p.items.select_related("product__unit"), "payments": p.payments.all(), "returns": p.returns.prefetch_related("items__purchase_item__product"),
           "txns": StockTransaction.objects.filter(reference_type="purchase", reference_id=p.pk).select_related("product"), "token": uuid.uuid4().hex,
           "methods": SupplierPayment.METHODS, "today": timezone.localdate().isoformat(), "supplier_outstanding": svc.supplier_outstanding(p.supplier)}
    return render(request, "inventory/purchase_detail.html", ctx)


@owner_required
@require_POST
def purchase_confirm(request, pk):
    try:
        p = svc.confirm_purchase(pk, request.user)
        messages.success(request, f"{p.purchase_number} confirmed. Stock inward posted for {p.items.count()} item(s).")
    except StockError as e:
        messages.error(request, str(e))
    return redirect("inventory:purchase_detail", pk=pk)


@owner_required
@require_POST
def purchase_cancel(request, pk):
    try:
        svc.cancel_purchase(pk, request.user)
        messages.success(request, "Purchase cancelled.")
    except StockError as e:
        messages.error(request, str(e))
    return redirect("inventory:purchase_detail", pk=pk)


@owner_required
@require_POST
def purchase_payment(request, pk):
    errs, p = [], request.POST
    amount = _dec(p.get("amount"), "Amount", errs, positive=True)
    pdate = _date(p.get("payment_date"), "Payment date", errs)
    if p.get("method") not in dict(SupplierPayment.METHODS):
        errs.append("Choose a payment method.")
    if not errs:
        try:
            pay = svc.record_supplier_payment(pk, amount=amount, method=p["method"], payment_date=pdate, reference=v.clean_str(p.get("reference")),
                                              remarks=v.clean_str(p.get("remarks")), token=p.get("token"), user=request.user)
            messages.success(request, f"Payment {pay.payment_number} of ₹{pay.amount:,.2f} recorded.")
        except StockError as e:
            errs.append(str(e))
    for e in errs:
        messages.error(request, e)
    return redirect("inventory:purchase_detail", pk=pk)


@owner_required
def purchase_return(request, pk):
    p = get_object_or_404(Purchase.objects.select_related("supplier"), pk=pk)
    if p.status != "confirmed":
        messages.error(request, "Only confirmed purchases can be returned.")
        return redirect("inventory:purchase_detail", pk=pk)
    lines = []
    for it in p.items.select_related("product__unit"):
        done = it.return_items.aggregate(t=Sum("quantity"))["t"] or Decimal(0)
        lines.append({"item": it, "returnable": it.quantity - done, "returned": done})
    errors = []
    if request.method == "POST":
        qtys = {}
        for ln in lines:
            raw = (request.POST.get(f"qty_{ln['item'].pk}") or "").strip()
            if raw:
                q = _dec(raw, ln["item"].product.name, errors, min_=Decimal(0), max_=10**7)
                if q:
                    qtys[ln["item"].pk] = q
        rdate = _date(request.POST.get("return_date"), "Return date", errors)
        if not errors:
            try:
                ret = svc.create_purchase_return(pk, quantities=qtys, return_date=rdate, remarks=v.clean_str(request.POST.get("remarks")), user=request.user)
                messages.success(request, f"Return {ret.return_number} recorded (₹{ret.total_amount:,.2f}). Stock reduced.")
                return redirect("inventory:purchase_detail", pk=pk)
            except StockError as e:
                errors.append(str(e))
    return render(request, "inventory/purchase_return.html", {"p": p, "lines": lines, "errors": errors, "today": timezone.localdate().isoformat(), "form": request.POST})


# ------------------------------------------------------------------ dashboard / ledger
@owner_required
def inventory_dashboard(request):
    prods = Product.objects.filter(is_active=True)
    value = prods.aggregate(t=Sum(ExpressionWrapper(F("current_stock") * F("purchase_price"), output_field=DecimalField(max_digits=18, decimal_places=2))))["t"] or 0
    low = svc.low_stock_products().select_related("unit", "category", "supplier")
    g = request.GET
    if g.get("category", "").isdigit():
        low = low.filter(category_id=g["category"])
    if g.get("supplier", "").isdigit():
        low = low.filter(supplier_id=g["supplier"])
    if g.get("q"):
        low = low.filter(name__icontains=g["q"]) | low.filter(code__icontains=g["q"])
    since = timezone.now() - timedelta(days=90)
    consumed = (StockTransaction.objects.filter(txn_type__in=StockTransaction.CONSUMPTION, txn_date__gte=since).values("product__code", "product__name")
                .annotate(total=Sum("qty_out")).order_by("-total")[:8])
    stats = [("Total Products", prods.count(), "box-seam", "primary"), ("Total Available Stock", f"{prods.aggregate(t=Sum('current_stock'))['t'] or 0:g}", "boxes", "info"),
             ("Inventory Valuation", f"₹{value:,.2f}", "currency-rupee", "success"), ("Low Stock Items", svc.low_stock_products().count(), "exclamation-triangle", "warning"),
             ("Out-of-Stock Items", prods.filter(current_stock__lte=0).count(), "x-octagon", "danger")]
    ctx = {"stats": stats, "low": low.order_by("available")[:25], "consumed": consumed,
           "inward": StockTransaction.objects.filter(qty_in__gt=0).select_related("product")[:8], "outward": StockTransaction.objects.filter(qty_out__gt=0).select_related("product")[:8],
           "categories": ProductCategory.objects.order_by("name"), "suppliers": Supplier.objects.order_by("name"), "g": g}
    return render(request, "inventory/dashboard.html", ctx)


@owner_required
def ledger(request):
    listing = build_listing(
        request, StockTransaction.objects.select_related("product", "created_by"), per_page=20, default_sort="-txn_date", date_field="txn_date", date_is_datetime=True,
        search_fields=("txn_number", "reference_number", "product__name", "product__code", "remarks"),
        sort_map={"date": "txn_date", "number": "txn_number", "product": "product__name", "type": "txn_type"},
        filters=[{"name": "type", "label": "Type", "field": "txn_type", "choices": StockTransaction.TYPES},
                 {"name": "product", "label": "Product", "field": "product_id", "choices": [(p.pk, f"{p.code} {p.name}") for p in Product.objects.order_by("code")]}])
    return render(request, "inventory/ledger.html", {"listing": listing})


# ------------------------------------------------------------------ adjustments
@owner_required
def adjustment_list(request):
    listing = build_listing(request, StockAdjustment.objects.select_related("created_by").prefetch_related("items__product"), date_field="adj_date",
                            search_fields=("adjustment_number", "reason", "items__product__name"), default_sort="-pk",
                            sort_map={"number": "adjustment_number", "date": "adj_date", "type": "adj_type"},
                            filters=[{"name": "type", "label": "Type", "field": "adj_type", "choices": StockAdjustment.TYPES}])
    return render(request, "inventory/adjustment_list.html", {"listing": listing})


@owner_required
def adjustment_create(request):
    errors, rows, form = [], [], {}
    if request.method == "POST":
        p = form = request.POST
        pids, dirs, qtys = p.getlist("product"), p.getlist("direction"), p.getlist("quantity")
        items = []
        for i in range(min(len(pids), MAX_ROWS)):
            rows.append({"product": pids[i], "direction": dirs[i] if i < len(dirs) else "out", "quantity": qtys[i] if i < len(qtys) else ""})
            if not pids[i] and not rows[-1]["quantity"]:
                continue
            e = []
            prod = Product.objects.filter(pk=pids[i], is_active=True).first() if pids[i].isdigit() else None
            if not prod:
                e.append("choose a product")
            if rows[-1]["direction"] not in ("in", "out"):
                e.append("choose increase/decrease")
            q = _dec(rows[-1]["quantity"], "Quantity", e, positive=True, max_=10**7)
            if e:
                errors.append(f"Row {i + 1}: " + "; ".join(e))
            else:
                items.append({"product": prod, "direction": rows[-1]["direction"], "quantity": q})
        adate = _date(p.get("adj_date"), "Date", errors)
        if not errors:
            try:
                adj = svc.create_adjustment(adj_type=p.get("adj_type", ""), adj_date=adate, reason=p.get("reason", ""), items=items, user=request.user)
                messages.success(request, f"Adjustment {adj.adjustment_number} posted.")
                return redirect("inventory:adjustment_detail", pk=adj.pk)
            except StockError as e:
                errors.append(str(e))
    else:
        form = {"adj_date": timezone.localdate().isoformat(), "adj_type": request.GET.get("type", "adjustment")}
    if not rows:
        rows = [{"product": "", "direction": "out", "quantity": ""}]
    return render(request, "inventory/adjustment_form.html", {"blank": BLANK, "form": form, "errors": errors, "rows": rows, "products": _product_options(), "types": StockAdjustment.TYPES})


@owner_required
def adjustment_detail(request, pk):
    a = get_object_or_404(StockAdjustment.objects.select_related("created_by"), pk=pk)
    return render(request, "inventory/adjustment_detail.html", {"a": a, "items": a.items.select_related("product__unit", "stock_txn")})
