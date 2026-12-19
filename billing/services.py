from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from audit import services as audit
from core.money import ZERO, compute_line, q2
from core.numbering import next_number

from .models import Invoice, InvoiceItem, Payment


class BillingError(Exception):
    """Business-rule violation (shown to the user)."""


@transaction.atomic
def create_issued_invoice(*, invoice_type, customer, invoice_date, lines, due_days=7, notes="", user=None):
    """lines: dicts {description, quantity, unit_price, discount, tax_rate, item_type, product?, serial_number?}. All maths here."""
    if not lines:
        raise BillingError("An invoice needs at least one line.")
    inv = Invoice.objects.create(invoice_number=next_number("invoice", invoice_date), invoice_type=invoice_type, customer=customer, invoice_date=invoice_date,
                                 due_date=invoice_date + timedelta(days=due_days), notes=notes, created_by=user, status="draft")
    sub = disc = charges = tax = ZERO
    for ln in lines:
        try:
            c = compute_line(ln["quantity"], ln["unit_price"], ln.get("discount", 0), ln.get("tax_rate", 0))
        except ValueError as e:
            raise BillingError(str(e))
        if ln.get("item_type") == "charge":
            charges += c["gross"]
        else:
            sub += c["gross"]
        disc += c["discount"]
        tax += c["tax"]
        InvoiceItem.objects.create(invoice=inv, item_type=ln.get("item_type", "product"), description=ln["description"][:250], product=ln.get("product"),
                                   serial_number=ln.get("serial_number", "")[:300], quantity=ln["quantity"], unit_price=ln["unit_price"], discount=c["discount"],
                                   tax_rate=ln.get("tax_rate", 0), taxable_amount=c["taxable"], tax_amount=c["tax"], line_total=c["total"])
    inv.subtotal, inv.discount_total, inv.other_charges, inv.tax_total = sub, disc, charges, tax
    inv.grand_total = sub - disc + charges + tax
    inv.status, inv.issued_at = "issued", timezone.now()
    inv.save()
    audit.log("billing", "invoice_generated", user=user, record_ref=inv.invoice_number, updated={"type": invoice_type, "customer": customer.customer_id, "grand_total": str(inv.grand_total)})
    return inv


def refresh_invoice_status(inv):
    if inv.status in ("draft", "cancelled"):
        return inv
    inv.paid_amount = inv.payments.filter(status="success").aggregate(t=Sum("amount"))["t"] or ZERO
    out = inv.grand_total - inv.paid_amount - inv.adjustment_amount
    if out <= 0:
        inv.status = "paid"
    elif inv.due_date and inv.due_date < timezone.localdate():
        inv.status = "overdue"
    elif inv.paid_amount > 0:
        inv.status = "partially_paid"
    else:
        inv.status = "issued"
    inv.save(update_fields=["paid_amount", "status"])
    return inv


def mark_overdue_invoices():
    return Invoice.objects.filter(status__in=["issued", "partially_paid"], due_date__lt=timezone.localdate()).update(status="overdue")


@transaction.atomic
def record_payment(invoice_id, *, amount, method, payment_date=None, reference="", remarks="", token=None, user=None, status="success", gateway_response=""):
    """Records a payment. Successful payments may never exceed the outstanding balance; failed/pending do not touch balances."""
    inv = Invoice.objects.select_for_update().get(pk=invoice_id)
    if inv.status in ("draft", "cancelled"):
        raise BillingError("Payments can only be recorded against issued invoices.")
    if token and Payment.objects.filter(request_token=token).exists():
        raise BillingError("This payment was already recorded (duplicate submission ignored).")
    if method not in dict(Payment.METHODS):
        raise BillingError("Choose a valid payment method.")
    amount = q2(amount)
    if amount <= 0:
        raise BillingError("Payment amount must be greater than zero.")
    if status == "success" and amount > inv.outstanding:
        raise BillingError(f"Payment exceeds the outstanding balance of {inv.outstanding:,.2f}.")
    pay = Payment.objects.create(payment_number=next_number("payment", payment_date or timezone.localdate()), invoice=inv, customer=inv.customer,
                                 payment_date=payment_date or timezone.localdate(), method=method, amount=amount, status=status,
                                 transaction_reference=reference, gateway_response=gateway_response, remarks=remarks, request_token=token or None, created_by=user)
    refresh_invoice_status(inv)
    audit.log("billing", "payment_recorded", user=user, record_ref=inv.invoice_number, updated={"payment": pay.payment_number, "amount": str(amount), "method": method, "status": status})
    return pay


def can_access_invoice(user, inv):
    if not user.is_authenticated or not user.is_active:
        return False
    if user.role_code == "owner":
        return True
    return user.role_code == "customer" and inv.customer.user_id == user.pk
