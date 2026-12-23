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
                                 receipt_number=next_number("receipt", payment_date or timezone.localdate()) if status == "success" else None,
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


# ================================================================== notifications
def notify_payment(pay):
    """Customer + owner notifications for every payment outcome (PDF §20.2). Deduplicated per payment and status."""
    from notifications.services import notify, notify_owners
    inv, st = pay.invoice, pay.status
    texts = {"success": ("Payment successful", f"We received ₹{pay.amount:,.2f} against invoice {inv.invoice_number}. Payment no. {pay.payment_number}."),
             "failed": ("Payment failed", f"Your payment of ₹{pay.amount:,.2f} for invoice {inv.invoice_number} failed. No amount was deducted from your balance. Please try again."),
             "pending": ("Payment pending", f"Your payment of ₹{pay.amount:,.2f} for invoice {inv.invoice_number} is pending verification. Your balance will update once it is confirmed.")}
    title, msg = texts[st]
    if pay.customer.user:
        notify(pay.customer.user, title, msg, notif_type="payment", module="billing", record_id=pay.pk, record_ref=pay.payment_number, dedupe_key=f"payment:{pay.pk}:{st}")
    owner_title = {"success": "Successful payment", "failed": "Failed payment", "pending": "Pending payment"}[st]
    notify_owners(owner_title, f"{pay.customer.name}: ₹{pay.amount:,.2f} on {inv.invoice_number} ({pay.get_method_display()}).", notif_type="payment", module="billing", record_id=pay.pk,
                  record_ref=pay.payment_number, email=False, dedupe_key=f"payment_owner:{pay.pk}:{st}")


def notify_invoice_generated(inv):
    from notifications.services import notify
    if inv.customer.user:
        notify(inv.customer.user, "Invoice generated", f"Invoice {inv.invoice_number} for ₹{inv.grand_total:,.2f} has been generated. Outstanding: ₹{inv.outstanding:,.2f}.", notif_type="invoice",
               module="billing", record_id=inv.pk, record_ref=inv.invoice_number, dedupe_key=f"invoice_generated:{inv.pk}")


# ================================================================== service invoices (§17)
def service_bill_lines(job):
    """Proposed lines for a completed job: services at the service-master rate, spare parts at the product-master price."""
    from core.models import BusinessProfile
    rate = BusinessProfile.get().default_tax_rate
    lines = [{"key": f"svc:{i.service_id}", "kind": "service", "description": i.service.name, "quantity": Decimal(1), "unit_price": i.standard_charge, "tax_rate": rate}
             for i in job.service_items.select_related("service")]
    lines += [{"key": f"part:{p.pk}", "kind": "spare_part", "description": p.product.name, "product": p.product, "quantity": p.quantity, "unit_price": p.product.selling_price, "tax_rate": p.product.tax_rate}
              for p in job.spare_parts.select_related("product").filter(status="issued")]
    return lines


@transaction.atomic
def create_service_invoice(job_id, *, overrides=None, discounts=None, extra_description="", extra_amount=0, reason="", user=None):
    """Owner-approved bill for a completed job. Warranty-covered work is billed at zero (full discount shown). Price changes need a reason and are audited."""
    from service.models import ServiceJob
    job = ServiceJob.objects.select_for_update().select_related("customer", "ro_unit", "service_request").get(pk=job_id)
    if job.status != "completed":
        raise BillingError("Bills can only be generated for completed and approved jobs.")
    if job.job_type == "installation":
        raise BillingError("Installation is billed on the sales invoice; no separate service bill is needed.")
    if Invoice.objects.filter(service_job=job).exclude(status="cancelled").exists():
        raise BillingError("A service bill already exists for this job. Cancel it first to reissue.")
    overrides, discounts = overrides or {}, discounts or {}
    base = service_bill_lines(job)
    warranty = job.coverage == "warranty"
    lines, adjustments = [], []
    for ln in base:
        price = overrides.get(ln["key"], ln["unit_price"])
        if price < 0:
            raise BillingError("Prices cannot be negative.")
        if q2(price) != q2(ln["unit_price"]):
            adjustments.append({"line": ln["description"], "from": str(ln["unit_price"]), "to": str(q2(price))})
        disc = q2(discounts.get(ln["key"], 0))
        gross = q2(ln["quantity"] * price)
        if warranty:
            disc = gross   # zero-charge warranty service: value shown, fully discounted
        elif disc > gross:
            raise BillingError(f"{ln['description']}: discount cannot exceed the line amount.")
        lines.append({"description": ln["description"] + (" (covered under warranty)" if warranty else ""), "product": ln.get("product"), "quantity": ln["quantity"], "unit_price": q2(price),
                      "discount": disc, "tax_rate": ln["tax_rate"], "item_type": ln["kind"]})
    if adjustments and not reason.strip():
        raise BillingError("A reason is required when prices are adjusted.")
    extra_amount = q2(extra_amount or 0)
    if extra_amount < 0:
        raise BillingError("Additional charges cannot be negative.")
    if extra_amount > 0:
        if not extra_description.strip():
            raise BillingError("Describe the additional charge.")
        from core.models import BusinessProfile
        lines.append({"description": extra_description.strip()[:200], "quantity": 1, "unit_price": extra_amount, "tax_rate": BusinessProfile.get().default_tax_rate, "item_type": "charge", "discount": 0})
    if not lines:
        raise BillingError("The job has no billable services or parts. Ask the technician to record services performed.")
    svc_date = timezone.localtime(job.completed_at).date() if job.completed_at else timezone.localdate()
    note = f"Service job {job.job_number} on {svc_date:%d-%m-%Y}" + (" · Warranty-covered repair (zero charge)" if warranty else "")
    inv = create_issued_invoice(invoice_type="service", customer=job.customer, invoice_date=timezone.localdate(), lines=lines, notes=note, user=user)
    Invoice.objects.filter(pk=inv.pk).update(service_job=job, ro_unit=job.ro_unit)   # link (non-financial); frozen-field guard applies to later saves
    inv.refresh_from_db()
    refresh_invoice_status(inv)
    if adjustments:
        audit.log("billing", "invoice_price_adjusted", user=user, record_ref=inv.invoice_number, updated={"adjustments": adjustments}, remarks=reason)
    return inv


@transaction.atomic
def issue_credit_note(invoice_id, amount, reason, user=None):
    from .models import CreditNote
    inv = Invoice.objects.select_for_update().get(pk=invoice_id)
    if inv.status in ("draft", "cancelled"):
        raise BillingError("Credit notes apply to issued invoices only.")
    amount = q2(amount)
    if amount <= 0:
        raise BillingError("The credit amount must be greater than zero.")
    if not reason.strip():
        raise BillingError("A reason is required for a credit note.")
    if amount > inv.grand_total - inv.adjustment_amount:
        raise BillingError(f"The credit cannot exceed the remaining invoice value of {inv.grand_total - inv.adjustment_amount:,.2f}.")
    cn = CreditNote.objects.create(credit_note_number=next_number("credit_note"), invoice=inv, amount=amount, reason=reason.strip()[:300], created_by=user)
    inv.adjustment_amount += amount
    inv.save(update_fields=["adjustment_amount"])
    refresh_invoice_status(inv)
    audit.log("billing", "credit_note_issued", user=user, record_ref=inv.invoice_number, updated={"credit_note": cn.credit_note_number, "amount": str(amount)}, remarks=reason)
    return cn


@transaction.atomic
def cancel_invoice(invoice_id, reason, user=None):
    """Controlled cancellation (service invoices only, nothing paid or pending). The job can then be re-billed."""
    inv = Invoice.objects.select_for_update().get(pk=invoice_id)
    if inv.invoice_type != "service":
        raise BillingError("Sales invoices cannot be cancelled. Issue a credit note instead.")
    if inv.status in ("draft", "cancelled"):
        raise BillingError("This invoice is already cancelled.")
    if inv.payments.filter(status__in=["success", "pending"]).exists() or inv.adjustment_amount:
        raise BillingError("An invoice with payments or credit notes cannot be cancelled. Issue a credit note instead.")
    if not reason.strip():
        raise BillingError("A reason is required to cancel an invoice.")
    inv.status = "cancelled"
    inv.notes = (inv.notes + f" | CANCELLED: {reason.strip()[:150]}").strip(" |")
    inv.save(update_fields=["status", "notes"])
    audit.log("billing", "invoice_cancelled", user=user, record_ref=inv.invoice_number, remarks=reason)
    return inv


# ================================================================== MockGateway payments (§18)
def pending_total(inv):
    return inv.payments.filter(status="pending").aggregate(t=Sum("amount"))["t"] or ZERO


def payable_amount(inv):
    return max(inv.outstanding - pending_total(inv), ZERO)


@transaction.atomic
def gateway_payment(invoice_id, *, amount, scenario, token=None, user=None):
    """Customer 'Pay Now' through the simulated gateway. Success updates the balance, failure never does, pending waits for verification."""
    from . import gateway
    from .models import PaymentTransaction
    inv = Invoice.objects.select_for_update().get(pk=invoice_id)
    if inv.status not in ("issued", "partially_paid", "overdue"):
        raise BillingError("This invoice is not open for payment.")
    if inv.payments.filter(status="pending").exists():
        raise BillingError("A payment for this invoice is still pending verification. Please wait until it is resolved.")
    amount = q2(amount)
    if amount <= 0:
        raise BillingError("Enter an amount greater than zero.")
    if amount > payable_amount(inv):
        raise BillingError(f"The amount cannot exceed the outstanding balance of ₹{inv.outstanding:,.2f}.")
    if scenario not in dict(gateway.SCENARIOS):
        raise BillingError("Choose a MockGateway scenario.")
    result = gateway.process(amount, scenario)
    pay = record_payment(inv.pk, amount=amount, method="mock_gateway", reference=result["reference"], token=token, user=user, status=result["status"],
                         gateway_response=str(result["response"]), remarks="MockGateway (simulation)")
    PaymentTransaction.objects.create(payment=pay, reference=result["reference"], status=result["status"], amount=amount, response=result["response"])
    return pay


@transaction.atomic
def resolve_pending_payment(payment_id, outcome, user=None):
    """Owner verification of a pending payment: success updates the balance, failed leaves it untouched."""
    from .models import PaymentTransaction
    if outcome not in ("success", "failed"):
        raise BillingError("Choose success or failed.")
    pay = Payment.objects.select_for_update().select_related("invoice").get(pk=payment_id)
    if pay.status != "pending":
        raise BillingError("Only pending payments can be resolved.")
    inv = Invoice.objects.select_for_update().get(pk=pay.invoice_id)
    if outcome == "success" and pay.amount > inv.outstanding:
        raise BillingError("The invoice balance is now lower than this payment (it was settled another way). Mark the payment as failed.")
    pay.status = outcome
    if outcome == "success":
        pay.receipt_number = next_number("receipt")
    pay.save(update_fields=["status", "receipt_number"])
    PaymentTransaction.objects.create(payment=pay, reference="MV-" + pay.payment_number, status=outcome, amount=pay.amount, response={"gateway": "MockGateway", "simulation": True, "verified_by": getattr(user, "username", "")})
    refresh_invoice_status(inv)
    audit.log("billing", "payment_resolved", user=user, record_ref=inv.invoice_number, updated={"payment": pay.payment_number, "outcome": outcome})
    return pay


def receipt_context(pay):
    inv = pay.invoice
    paid_upto = inv.payments.filter(status="success", pk__lte=pay.pk).aggregate(t=Sum("amount"))["t"] or ZERO
    return {"pay": pay, "inv": inv, "remaining": max(inv.grand_total - inv.adjustment_amount - paid_upto, ZERO)}
