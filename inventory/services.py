"""All stock/purchase business rules. `post_stock` is the ONLY writer of Product.current_stock."""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from audit import services as audit
from core.numbering import next_number
from masters.models import Product, Supplier
from notifications.services import notify_owners

from .models import (Purchase, PurchaseItem, PurchaseReturn, PurchaseReturnItem, StockAdjustment, StockAdjustmentItem, StockReservation,
                     StockTransaction, SupplierPayment)

TWO = Decimal("0.01")
ZERO = Decimal("0")


class StockError(Exception):
    """Business-rule violation (shown to the user)."""


def q2(x):
    return Decimal(x).quantize(TWO, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ availability
def reserved_qty(product_id):
    return StockReservation.objects.filter(product_id=product_id, status="reserved").aggregate(t=Sum("quantity"))["t"] or ZERO


def available_stock(product):
    """Physical minus reserved, always read fresh from the database (never from a possibly stale instance)."""
    current = Product.objects.filter(pk=product.pk).values_list("current_stock", flat=True).get()
    return current - reserved_qty(product.pk)


def products_with_available(qs=None):
    """Annotate products with reserved + available quantities (available = physical - reserved)."""
    reserved = (StockReservation.objects.filter(product=OuterRef("pk"), status="reserved").order_by().values("product")
                .annotate(t=Sum("quantity")).values("t"))
    qs = Product.objects.all() if qs is None else qs
    return qs.annotate(reserved=Coalesce(Subquery(reserved, output_field=DecimalField()), Value(ZERO), output_field=DecimalField()),
                       available=F("current_stock") - Coalesce(Subquery(reserved, output_field=DecimalField()), Value(ZERO), output_field=DecimalField()))


def low_stock_products(qs=None):
    return products_with_available(qs).filter(is_active=True, available__lte=F("min_stock_level"))


# ------------------------------------------------------------------ ledger
@transaction.atomic
def post_stock(product_id, *, txn_type, qty_in=ZERO, qty_out=ZERO, reference_type="", reference_number="", reference_id=None,
               remarks="", user=None, idempotency_key=None, respect_reservations=True):
    """Post one ledger row and update the product balance atomically. Idempotent per `idempotency_key`."""
    qty_in, qty_out = Decimal(qty_in), Decimal(qty_out)
    if (qty_in > 0) == (qty_out > 0) or qty_in < 0 or qty_out < 0:
        raise StockError("A stock movement must be either an inward or an outward quantity greater than zero.")
    if idempotency_key:
        existing = StockTransaction.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    product = Product.objects.select_for_update().get(pk=product_id)  # write lock held by SQLite IMMEDIATE transaction
    prev = product.current_stock
    if qty_out > 0:
        limit = prev - (reserved_qty(product.pk) if respect_reservations else ZERO)
        if qty_out > limit:
            raise StockError(f"Insufficient stock for {product.name}: available {limit:g}, requested {qty_out:g}.")
    new = prev + qty_in - qty_out
    txn = StockTransaction.objects.create(
        txn_number=next_number("stock"), product=product, txn_type=txn_type, reference_type=reference_type, reference_number=reference_number,
        reference_id=reference_id, qty_in=qty_in, qty_out=qty_out, previous_balance=prev, new_balance=new, created_by=user,
        remarks=remarks[:300], idempotency_key=idempotency_key)
    Product.objects.filter(pk=product.pk).update(current_stock=new)
    if qty_out > 0 and prev - reserved_qty(product.pk) > product.min_stock_level >= new - reserved_qty(product.pk):  # crossed down into low stock
        notify_owners("Low stock alert", f"{product.name} ({product.code}) is at {new:g} (minimum {product.min_stock_level:g}).",
                      notif_type="low_stock", module="inventory", record_id=product.pk, record_ref=product.code, dedupe_key=f"low_stock:{product.pk}:{txn.pk}")
    return txn


@transaction.atomic
def record_opening(product, user=None):
    """Ledger row for a product's opening stock (call once at product creation)."""
    if product.opening_stock <= 0:
        return None
    key = f"opening:{product.pk}"
    if StockTransaction.objects.filter(idempotency_key=key).exists():
        return None
    return StockTransaction.objects.create(
        txn_number=next_number("stock"), product=product, txn_type="opening", reference_type="product", reference_number=product.code,
        reference_id=product.pk, qty_in=product.opening_stock, previous_balance=ZERO, new_balance=product.opening_stock, created_by=user,
        remarks="Opening stock", idempotency_key=key)


def sync_opening_ledger():
    """Idempotent backfill for products created without a ledger row."""
    n = 0
    for p in Product.objects.filter(opening_stock__gt=0):
        if record_opening(p):
            n += 1
    return n


def check_integrity():
    """Return products whose ledger does not add up to current_stock."""
    bad = []
    for p in Product.objects.all():
        agg = StockTransaction.objects.filter(product=p).aggregate(i=Sum("qty_in"), o=Sum("qty_out"))
        bal = (agg["i"] or ZERO) - (agg["o"] or ZERO)
        if bal != p.current_stock:
            bad.append((p.code, bal, p.current_stock))
    return bad


# ------------------------------------------------------------------ reservations (used by service jobs, Day 5)
@transaction.atomic
def reserve(product, qty, *, reference_type, reference_id, reference_number=""):
    qty = Decimal(qty)
    p = Product.objects.select_for_update().get(pk=product.pk)
    if qty <= 0:
        raise StockError("Quantity must be positive.")
    if qty > available_stock(p):
        raise StockError(f"Insufficient stock for {p.name}: available {available_stock(p):g}, requested {qty:g}.")
    return StockReservation.objects.create(product=p, quantity=qty, reference_type=reference_type, reference_id=reference_id, reference_number=reference_number)


@transaction.atomic
def release_reservation(res):
    res = StockReservation.objects.select_for_update().get(pk=res.pk)
    if res.status == "reserved":
        res.status, res.resolved_at = "released", timezone.now()
        res.save(update_fields=["status", "resolved_at"])
    return res


@transaction.atomic
def issue_reservation(res, *, txn_type, user=None):
    """Physically issue reserved stock exactly once (idempotent)."""
    res = StockReservation.objects.select_for_update().get(pk=res.pk)
    if res.status == "issued":
        return res.issue_txn
    if res.status != "reserved":
        raise StockError("Reservation is not active.")
    txn = post_stock(res.product_id, txn_type=txn_type, qty_out=res.quantity, reference_type=res.reference_type, reference_number=res.reference_number,
                     reference_id=res.reference_id, user=user, idempotency_key=f"reservation:{res.pk}:issue", respect_reservations=False)
    res.status, res.issue_txn, res.resolved_at = "issued", txn, timezone.now()
    res.save(update_fields=["status", "issue_txn", "resolved_at"])
    return txn


# ------------------------------------------------------------------ purchase maths
def compute_line(qty, unit_price, discount, tax_rate):
    gross = q2(Decimal(qty) * Decimal(unit_price))
    discount = q2(discount)
    if discount > gross:
        raise StockError("Line discount cannot exceed the line amount.")
    taxable = gross - discount
    tax = q2(taxable * Decimal(tax_rate) / 100)
    return {"gross": gross, "discount": discount, "taxable": taxable, "tax": tax, "total": taxable + tax}


@transaction.atomic
def save_purchase(*, purchase=None, supplier, purchase_date, supplier_invoice_number="", remarks="", items, user=None):
    """Create or replace a DRAFT purchase. `items`: list of dicts product, quantity, unit_price, discount, tax_rate. Totals computed here."""
    if purchase is not None and purchase.status != "draft":
        raise StockError("Only draft purchases can be edited. Use a purchase return or stock adjustment to correct a confirmed purchase.")
    if not items:
        raise StockError("Add at least one product.")
    if len({i["product"].pk for i in items}) != len(items):
        raise StockError("Each product can appear only once in a purchase.")
    if supplier_invoice_number:
        dup = Purchase.objects.filter(supplier=supplier, supplier_invoice_number__iexact=supplier_invoice_number).exclude(status="cancelled")
        if purchase:
            dup = dup.exclude(pk=purchase.pk)
        if dup.exists():
            raise StockError("This supplier invoice number is already recorded for the supplier.")
    created = purchase is None
    if created:
        purchase = Purchase(purchase_number=next_number("purchase", purchase_date), created_by=user)
    previous = None if created else {"supplier": purchase.supplier.name, "grand_total": str(purchase.grand_total)}
    purchase.supplier, purchase.purchase_date, purchase.supplier_invoice_number, purchase.remarks = supplier, purchase_date, supplier_invoice_number, remarks
    sub = disc = tax = ZERO
    rows = []
    for it in items:
        c = compute_line(it["quantity"], it["unit_price"], it["discount"], it["tax_rate"])
        sub, disc, tax = sub + c["gross"], disc + c["discount"], tax + c["tax"]
        rows.append((it, c))
    purchase.subtotal, purchase.discount_total, purchase.tax_total = sub, disc, tax
    purchase.grand_total = sub - disc + tax
    purchase.save()
    purchase.items.all().delete()
    PurchaseItem.objects.bulk_create([PurchaseItem(purchase=purchase, product=it["product"], quantity=it["quantity"], unit_price=it["unit_price"],
                                                   discount=c["discount"], tax_rate=it["tax_rate"], taxable_amount=c["taxable"], tax_amount=c["tax"],
                                                   line_total=c["total"]) for it, c in rows])
    audit.log("purchase", "purchase_created" if created else "purchase_updated", user=user, record_ref=purchase.purchase_number, previous=previous,
              updated={"supplier": supplier.name, "grand_total": str(purchase.grand_total), "items": len(rows)})
    return purchase


@transaction.atomic
def confirm_purchase(purchase_id, user=None):
    """Draft -> Confirmed, posting stock inward exactly once."""
    p = Purchase.objects.select_for_update().get(pk=purchase_id)
    if p.status != "draft":
        raise StockError("Only draft purchases can be confirmed.")
    if p.stock_posted:
        raise StockError("Stock has already been posted for this purchase.")
    items = list(p.items.select_related("product"))
    if not items:
        raise StockError("A purchase needs at least one item.")
    if not p.supplier.is_active:
        raise StockError("The supplier is inactive.")
    for it in items:
        if not it.product.is_active:
            raise StockError(f"Product {it.product.code} is inactive.")
        post_stock(it.product_id, txn_type="purchase_inward", qty_in=it.quantity, reference_type="purchase", reference_number=p.purchase_number,
                   reference_id=p.pk, user=user, idempotency_key=f"purchase:{p.pk}:item:{it.pk}:in", remarks=f"Purchase from {p.supplier.name}")
    p.status, p.stock_posted, p.confirmed_at = "confirmed", True, timezone.now()
    p.save(update_fields=["status", "stock_posted", "confirmed_at"])
    audit.log("purchase", "purchase_confirmed", user=user, record_ref=p.purchase_number, updated={"grand_total": str(p.grand_total), "items": len(items)})
    notify_owners("Purchase confirmed", f"{p.purchase_number} from {p.supplier.name} confirmed - {p.grand_total:,.2f}", notif_type="purchase", module="inventory",
                  record_id=p.pk, record_ref=p.purchase_number, email=False, dedupe_key=f"purchase_confirmed:{p.pk}")
    return p


@transaction.atomic
def cancel_purchase(purchase_id, user=None):
    p = Purchase.objects.select_for_update().get(pk=purchase_id)
    if p.status != "draft":
        raise StockError("Only draft purchases can be cancelled. For confirmed purchases create a purchase return.")
    p.status = "cancelled"
    p.save(update_fields=["status"])  # number is kept and never reused
    audit.log("purchase", "purchase_cancelled", user=user, record_ref=p.purchase_number)
    return p


def refresh_payment_status(p):
    p.paid_amount = p.payments.aggregate(t=Sum("amount"))["t"] or ZERO
    p.returned_amount = p.returns.aggregate(t=Sum("total_amount"))["t"] or ZERO
    bal = p.balance
    p.payment_status = "paid" if bal <= 0 else ("partial" if p.paid_amount > 0 else "unpaid")
    p.save(update_fields=["paid_amount", "returned_amount", "payment_status"])


@transaction.atomic
def record_supplier_payment(purchase_id, *, amount, method, payment_date, reference="", remarks="", token=None, user=None):
    p = Purchase.objects.select_for_update().get(pk=purchase_id)
    if p.status != "confirmed":
        raise StockError("Payments can only be recorded against confirmed purchases.")
    if token and SupplierPayment.objects.filter(request_token=token).exists():
        raise StockError("This payment was already recorded (duplicate submission ignored).")
    amount = q2(amount)
    if amount <= 0:
        raise StockError("Payment amount must be greater than zero.")
    if amount > p.balance:
        raise StockError(f"Payment exceeds the outstanding balance of {p.balance:,.2f}.")
    pay = SupplierPayment.objects.create(payment_number=next_number("supplier_payment", payment_date), purchase=p, payment_date=payment_date, amount=amount,
                                         method=method, reference=reference, remarks=remarks, request_token=token or None, created_by=user)
    refresh_payment_status(p)
    audit.log("purchase", "supplier_payment", user=user, record_ref=p.purchase_number, updated={"payment": pay.payment_number, "amount": str(amount), "method": method})
    return pay


@transaction.atomic
def create_purchase_return(purchase_id, *, quantities, return_date, remarks="", user=None):
    """quantities: {purchase_item_id: Decimal}. Generates separate stock-out rows linked to the original purchase."""
    p = Purchase.objects.select_for_update().get(pk=purchase_id)
    if p.status != "confirmed":
        raise StockError("Only confirmed purchases can be returned.")
    lines = [(pk, Decimal(q)) for pk, q in quantities.items() if Decimal(q) > 0]
    if not lines:
        raise StockError("Enter a return quantity for at least one item.")
    ret = PurchaseReturn.objects.create(return_number=next_number("purchase_return", return_date), purchase=p, return_date=return_date, remarks=remarks, created_by=user)
    total = ZERO
    for item_id, qty in lines:
        it = p.items.select_related("product").filter(pk=item_id).first()
        if not it:
            raise StockError("Invalid purchase item.")
        already = it.return_items.aggregate(t=Sum("quantity"))["t"] or ZERO
        if qty > it.quantity - already:
            raise StockError(f"{it.product.name}: only {it.quantity - already:g} can still be returned.")
        amount = q2(it.line_total * qty / it.quantity)
        txn = post_stock(it.product_id, txn_type="supplier_return", qty_out=qty, reference_type="purchase", reference_number=p.purchase_number,
                         reference_id=p.pk, user=user, remarks=f"Return {ret.return_number}", idempotency_key=f"preturn:{ret.pk}:item:{it.pk}")
        PurchaseReturnItem.objects.create(purchase_return=ret, purchase_item=it, quantity=qty, amount=amount, stock_txn=txn)
        total += amount
    ret.total_amount = total
    ret.save(update_fields=["total_amount"])
    refresh_payment_status(p)
    audit.log("purchase", "purchase_returned", user=user, record_ref=p.purchase_number, updated={"return": ret.return_number, "amount": str(total)})
    return ret


def supplier_outstanding(supplier):
    agg = Purchase.objects.filter(supplier=supplier, status="confirmed").aggregate(g=Sum("grand_total"), p=Sum("paid_amount"), r=Sum("returned_amount"))
    return (agg["g"] or ZERO) - (agg["p"] or ZERO) - (agg["r"] or ZERO)


# ------------------------------------------------------------------ adjustments
ADJ_TXN = {"adjustment": "stock_adjustment", "correction": "stock_correction", "damaged": "damaged", "customer_return": "customer_return"}


@transaction.atomic
def create_adjustment(*, adj_type, adj_date, reason, items, user=None):
    """items: [{product, direction('in'|'out'), quantity}]. Posts immediately; never edits history."""
    if adj_type not in ADJ_TXN:
        raise StockError("Invalid adjustment type.")
    if not reason.strip():
        raise StockError("A reason is required for every stock adjustment.")
    if not items:
        raise StockError("Add at least one product.")
    if len({i["product"].pk for i in items}) != len(items):
        raise StockError("Each product can appear only once in an adjustment.")
    for it in items:
        if adj_type == "damaged" and it["direction"] != "out":
            raise StockError("Damaged stock can only reduce stock.")
        if adj_type == "customer_return" and it["direction"] != "in":
            raise StockError("Customer returns can only increase stock.")
    adj = StockAdjustment.objects.create(adjustment_number=next_number("adjustment", adj_date), adj_type=adj_type, adj_date=adj_date, reason=reason.strip(), created_by=user)
    for it in items:
        qty = Decimal(it["quantity"])
        txn = post_stock(it["product"].pk, txn_type=ADJ_TXN[adj_type], qty_in=qty if it["direction"] == "in" else ZERO, qty_out=qty if it["direction"] == "out" else ZERO,
                         reference_type="adjustment", reference_number=adj.adjustment_number, reference_id=adj.pk, user=user, remarks=adj.reason,
                         idempotency_key=f"adjustment:{adj.pk}:product:{it['product'].pk}")
        StockAdjustmentItem.objects.create(adjustment=adj, product=it["product"], direction=it["direction"], quantity=qty, stock_txn=txn)
    audit.log("inventory", "stock_adjustment", user=user, record_ref=adj.adjustment_number, updated={"type": adj_type, "reason": reason[:100], "items": len(items)})
    return adj
