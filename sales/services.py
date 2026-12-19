import re
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from audit import services as audit
from billing import services as billing
from billing.services import BillingError
from core.models import BusinessProfile
from core.money import ZERO, compute_line, q2
from core.numbering import next_number
from inventory import services as inventory
from inventory.services import StockError
from machines import services as machines
from machines.services import MachineError
from notifications.services import notify

from .models import Sale, SaleItem
from .signals import sale_confirmed


class SaleError(Exception):
    pass


ERRORS = (SaleError, StockError, BillingError, MachineError)


def split_serials(text):
    return [machines.norm_serial(s) for s in re.split(r"[,\n;]+", text or "") if s.strip()]


@transaction.atomic
def save_sale(*, sale=None, customer, sale_date, items, installation_charges=0, delivery_charges=0, include_installation=False, installation_address="", remarks="", user=None):
    """Create/replace a DRAFT sale. Prices and tax rates are taken from the product master (never from the client); totals computed here."""
    if sale is not None and sale.status != "draft":
        raise SaleError("Only draft sales can be edited.")
    if not customer.is_active:
        raise SaleError("The customer is inactive.")
    if not items:
        raise SaleError("Add at least one product.")
    if len({i["product"].pk for i in items}) != len(items):
        raise SaleError("Each product can appear only once in a sale.")
    inst, deliv = q2(installation_charges), q2(delivery_charges)
    if inst < 0 or deliv < 0:
        raise SaleError("Charges cannot be negative.")
    all_serials = []
    for it in items:
        it["serials"] = [machines.norm_serial(x) for x in it["serials"] if machines.norm_serial(x)]
        p, qty = it["product"], Decimal(it["quantity"])
        if not p.is_active:
            raise SaleError(f"{p.name} is inactive.")
        if qty <= 0:
            raise SaleError("Quantities must be positive.")
        if p.product_type == "complete_unit":
            if qty != qty.to_integral_value():
                raise SaleError(f"{p.name}: complete RO units must be sold in whole numbers.")
            if len(it["serials"]) > qty:
                raise SaleError(f"{p.name}: more serial numbers than quantity.")
            for s in it["serials"]:
                if machines.serial_exists(s):
                    raise SaleError(f"Serial number {s} is already registered to another machine.")
            all_serials += it["serials"]
        elif it["serials"]:
            raise SaleError(f"{p.name}: serial numbers apply only to complete RO units.")
    if len(set(all_serials)) != len(all_serials):
        raise SaleError("The same serial number is entered more than once.")
    created = sale is None
    if created:
        sale = Sale(sale_number=next_number("sale", sale_date), created_by=user)
    rate = BusinessProfile.get().default_tax_rate
    sale.customer, sale.sale_date, sale.remarks = customer, sale_date, remarks
    sale.include_installation = include_installation
    sale.installation_address = installation_address or customer.full_address
    sale.installation_charges, sale.delivery_charges, sale.charge_tax_rate = inst, deliv, rate
    sub = disc = tax = ZERO
    rows = []
    for it in items:
        p = it["product"]
        try:
            c = compute_line(it["quantity"], p.selling_price, it["discount"], p.tax_rate)
        except ValueError as e:
            raise SaleError(f"{p.name}: {e}")
        sub, disc, tax = sub + c["gross"], disc + c["discount"], tax + c["tax"]
        rows.append((it, c))
    charge_tax = q2((inst + deliv) * rate / 100)
    sale.subtotal, sale.discount_total, sale.tax_total = sub, disc, tax + charge_tax
    sale.grand_total = sub - disc + inst + deliv + sale.tax_total
    sale.save()
    sale.items.all().delete()
    SaleItem.objects.bulk_create([SaleItem(sale=sale, product=it["product"], quantity=it["quantity"], unit_price=it["product"].selling_price, discount=c["discount"],
                                           tax_rate=it["product"].tax_rate, taxable_amount=c["taxable"], tax_amount=c["tax"], line_total=c["total"],
                                           serial_numbers=",".join(it["serials"])) for it, c in rows])
    audit.log("sales", "sale_created" if created else "sale_updated", user=user, record_ref=sale.sale_number, updated={"customer": customer.customer_id, "grand_total": str(sale.grand_total)})
    return sale


def confirm_sale(sale_id, *, user=None, payment_amount=0, payment_method="", reference="", token=None):
    """Draft -> Confirmed: invoice, stock outward (once), machine + warranty registration, installation trigger, optional first payment. All-or-nothing."""
    payment_amount = q2(payment_amount or 0)
    with transaction.atomic():
        sale = Sale.objects.select_for_update().select_related("customer").get(pk=sale_id)
        if sale.status != "draft":
            raise SaleError("Only draft sales can be confirmed.")
        if not sale.customer.is_active:
            raise SaleError("The customer is inactive.")
        items = list(sale.items.select_related("product__ro_model"))
        if not items:
            raise SaleError("A sale needs at least one item.")
        if payment_amount < 0 or payment_amount > sale.grand_total:
            raise SaleError("The payment cannot be negative or exceed the sale total.")
        if payment_amount > 0 and payment_method not in ("cash", "upi", "card", "net_banking"):
            raise SaleError("Choose a payment method for the payment received.")
        # validate machines first so nothing is half-done
        for it in items:
            p = it.product
            if p.product_type == "complete_unit":
                if not p.ro_model:
                    raise SaleError(f"{p.name} has no RO model assigned in the product master.")
                if len(it.serial_list) != int(it.quantity):
                    raise SaleError(f"{p.name}: enter exactly {int(it.quantity)} serial number(s) to register each machine.")
                for s in it.serial_list:
                    if machines.serial_exists(s):
                        raise SaleError(f"Serial number {s} is already registered.")
        lines = []
        for it in items:
            lines.append({"description": it.product.name, "product": it.product, "serial_number": ", ".join(it.serial_list), "quantity": it.quantity, "unit_price": it.unit_price,
                          "discount": it.discount, "tax_rate": it.tax_rate, "item_type": "product"})
        if sale.installation_charges > 0:
            lines.append({"description": "Installation charges", "quantity": 1, "unit_price": sale.installation_charges, "tax_rate": sale.charge_tax_rate, "item_type": "charge"})
        if sale.delivery_charges > 0:
            lines.append({"description": "Delivery charges", "quantity": 1, "unit_price": sale.delivery_charges, "tax_rate": sale.charge_tax_rate, "item_type": "charge"})
        inv = billing.create_issued_invoice(invoice_type="sale", customer=sale.customer, invoice_date=sale.sale_date, lines=lines, notes=f"Sale {sale.sale_number}", user=user)
        if inv.grand_total != sale.grand_total:
            raise SaleError("Invoice total does not match the sale total. Please re-save the sale.")
        for it in items:  # stock deduction - once per item (idempotent keys)
            inventory.post_stock(it.product_id, txn_type="sale_outward", qty_out=it.quantity, reference_type="sale", reference_number=sale.sale_number, reference_id=sale.pk,
                                 user=user, idempotency_key=f"sale:{sale.pk}:item:{it.pk}:out", remarks=f"Sale to {sale.customer.name}")
        units = []
        for it in items:
            if it.product.product_type != "complete_unit":
                continue
            for s in it.serial_list:
                units.append(machines.register_unit(
                    customer=sale.customer, ro_model=it.product.ro_model, serial_number=s, installation_address=sale.installation_address, purchase_date=sale.sale_date,
                    purchase_invoice=inv, product=it.product, status="pending_installation" if sale.include_installation else "active", source="sale",
                    start_warranty_now=not sale.include_installation, user=user))
        pay = None
        if payment_amount > 0:
            pay = billing.record_payment(inv.pk, amount=payment_amount, method=payment_method, payment_date=sale.sale_date, reference=reference, token=token, user=user,
                                         remarks=f"Paid at sale {sale.sale_number}")
        sale.status, sale.invoice, sale.confirmed_at, sale.payment_method = "confirmed", inv, timezone.now(), payment_method if pay else ""
        sale.save()
        audit.log("sales", "sale_confirmed", user=user, record_ref=sale.sale_number, updated={"invoice": inv.invoice_number, "machines": [u.unit_id for u in units], "paid": str(payment_amount)})
        if sale.include_installation and units:
            sale_confirmed.send(sender=Sale, sale=sale, units=units, user=user)
    _notify(sale, inv, pay)
    inv.refresh_from_db()
    return sale, inv, units


def _notify(sale, inv, pay):
    u = sale.customer.user
    if not u:
        return
    notify(u, "RO purchase confirmed", f"Thank you! Your purchase {sale.sale_number} is confirmed. Total ₹{sale.grand_total:,.2f}."
           + (" Installation will be scheduled shortly." if sale.include_installation else ""), notif_type="sale", module="sales", record_id=sale.pk, record_ref=sale.sale_number,
           dedupe_key=f"sale_confirmed:{sale.pk}")
    notify(u, "Invoice generated", f"Invoice {inv.invoice_number} for ₹{inv.grand_total:,.2f} has been generated. Outstanding: ₹{inv.outstanding:,.2f}.", notif_type="invoice",
           module="billing", record_id=inv.pk, record_ref=inv.invoice_number, dedupe_key=f"invoice_generated:{inv.pk}")
    if pay:
        notify(u, "Payment successful", f"We received ₹{pay.amount:,.2f} against invoice {inv.invoice_number}. Payment no. {pay.payment_number}.", notif_type="payment",
               module="billing", record_id=pay.pk, record_ref=pay.payment_number, dedupe_key=f"payment_success:{pay.pk}")


@transaction.atomic
def cancel_sale(sale_id, user=None):
    sale = Sale.objects.select_for_update().get(pk=sale_id)
    if sale.status != "draft":
        raise SaleError("Only draft sales can be cancelled. For confirmed sales use a credit note / stock return.")
    sale.status = "cancelled"
    sale.save(update_fields=["status"])
    audit.log("sales", "sale_cancelled", user=user, record_ref=sale.sale_number)
    return sale
