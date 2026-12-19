from datetime import date, timedelta
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.services import create_user
from audit.models import AuditLog
from billing import services as billing
from billing.models import Invoice, InvoiceItem, Payment
from customers import services as cs
from inventory import services as inv
from inventory.models import StockTransaction
from machines import services as ms
from machines.models import ROUnit, Warranty
from masters.models import Product, ProductCategory, ROBrand, ROModel, Unit
from notifications.models import Notification
from sales import services as svc
from sales.models import Sale
from sales.signals import sale_confirmed

PW = "project123"
TODAY = date.today()


class Base(TestCase):
    def setUp(self):
        self.owner = create_user(username="sifan", email="sifan@x.com", password=PW, role_code="owner", full_name="Sifan", mobile="9000000001")
        self.cuser = create_user(username="c@x.com", email="c@x.com", password=PW, role_code="customer", full_name="Cust", mobile="9000000003")
        self.cuser2 = create_user(username="c2@x.com", email="c2@x.com", password=PW, role_code="customer", full_name="Cust2", mobile="9000000004")
        self.cust = cs.attach_registered_user(self.cuser, name="Cust", mobile="9000000003", address="1 Road", city="Blr", state="KA", pincode="560001")
        self.cust2 = cs.attach_registered_user(self.cuser2, name="Cust2", mobile="9000000004", address="2 Road", city="Blr", state="KA", pincode="560001")
        brand = ROBrand.objects.create(name="AquaPure")
        self.model = ROModel.objects.create(brand=brand, name="Pure 7L", model_number="AP7", ro_type="ro_uv", warranty_months=12, filter_interval_days=180)
        cat, unit = ProductCategory.objects.create(name="Cat"), Unit.objects.create(name="Unit")
        mk = lambda n, c, t, price, **kw: Product.objects.create(name=n, code=c, category=cat, unit=unit, product_type=t, purchase_price=price / 2, selling_price=price, tax_rate=18, min_stock_level=1, **kw)
        self.ro = mk("RO 7L", "PRD-RO", "complete_unit", 10000, ro_model=self.model)
        self.filt = mk("Filter", "PRD-F", "filter", 200)
        inv.post_stock(self.ro.pk, txn_type="purchase_inward", qty_in=D("5"))
        inv.post_stock(self.filt.pk, txn_type="purchase_inward", qty_in=D("20"))

    def stock(self, p):
        p.refresh_from_db(); return p.current_stock

    def draft(self, serials=("SN-1",), qty=1, install=True, inst_charge=500, deliv=100, disc=0, extra_filter=2):
        items = [{"product": self.ro, "quantity": D(qty), "discount": D(disc), "serials": list(serials)}]
        if extra_filter:
            items.append({"product": self.filt, "quantity": D(extra_filter), "discount": D(0), "serials": []})
        return svc.save_sale(customer=self.cust, sale_date=TODAY, items=items, installation_charges=D(inst_charge), delivery_charges=D(deliv), include_installation=install, user=self.owner)

    def login(self, who="sifan", pw=PW):
        self.client.post(reverse("accounts:login"), {"identifier": who, "password": pw})


class SaleSaveTests(Base):
    def test_prices_from_master_and_totals(self):
        s = self.draft()
        # RO 10000 + 2 filters 400 = 10400 ; charges 600 ; tax: 10400*18% = 1872 + 600*18% = 108 -> 1980
        self.assertEqual((s.subtotal, s.tax_total, s.grand_total), (D("10400.00"), D("1980.00"), D("12980.00")))
        self.assertRegex(s.sale_number, r"^SAL-\d{4}-0001$")
        self.assertEqual(s.items.get(product=self.ro).unit_price, D("10000.00"))
        self.assertEqual(StockTransaction.objects.filter(txn_type="sale_outward").count(), 0)  # draft: no stock effect

    def test_validation_rules(self):
        with self.assertRaises(svc.SaleError): self.draft(qty=1, serials=("A", "B"))       # more serials than qty
        with self.assertRaises(svc.SaleError): self.draft(qty="1.5", serials=())            # fractional unit
        with self.assertRaises(svc.SaleError): self.draft(qty=2, serials=("A", "a"))        # duplicate serial
        with self.assertRaises(svc.SaleError): self.draft(disc=999999)                      # discount > line
        with self.assertRaises(svc.SaleError): self.draft(inst_charge=-1)
        with self.assertRaises(svc.SaleError):
            svc.save_sale(customer=self.cust, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(1), "discount": D(0), "serials": ["X"]}])   # serial on non-unit
        self.cust.status = "inactive"; self.cust.save()
        with self.assertRaises(svc.SaleError): self.draft()
        self.assertEqual(Sale.objects.count(), 0)

    def test_serial_already_registered_rejected(self):
        ms.register_unit(customer=self.cust2, ro_model=self.model, serial_number="sn-1", installation_address="x")
        with self.assertRaises(svc.SaleError): self.draft(serials=("SN-1",))


class ConfirmSaleTests(Base):
    def test_confirm_full_flow(self):
        received = []
        sale_confirmed.connect(lambda sender, **kw: received.append(kw), weak=False, dispatch_uid="t1")
        s = self.draft()
        sale, invoice, units = svc.confirm_sale(s.pk, user=self.owner, payment_amount=D("5000"), payment_method="cash")
        self.assertEqual((self.stock(self.ro), self.stock(self.filt)), (4, 18))
        self.assertEqual(StockTransaction.objects.filter(txn_type="sale_outward").count(), 2)
        self.assertEqual((invoice.grand_total, invoice.paid_amount, invoice.outstanding, invoice.status), (D("12980.00"), D("5000.00"), D("7980.00"), "partially_paid"))
        self.assertEqual(invoice.items.count(), 4)  # 2 products + installation + delivery
        self.assertEqual(invoice.items.get(product=self.ro).serial_number, "SN-1")
        u = units[0]
        self.assertEqual((u.serial_number, u.status, u.purchase_invoice_id, u.customer_id, u.source), ("SN-1", "pending_installation", invoice.pk, self.cust.pk, "sale"))
        w = u.warranties.get(); self.assertEqual((w.status, w.start_date, w.duration_months), ("not_started", None, 12))
        sale.refresh_from_db(); self.assertEqual((sale.status, sale.invoice_id, sale.payment_method), ("confirmed", invoice.pk, "cash"))
        self.assertEqual(len(received), 1); self.assertEqual(received[0]["units"], units)   # installation trigger
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="RO purchase confirmed").exists())
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Invoice generated").exists())
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Payment successful").exists())
        self.assertTrue(AuditLog.objects.filter(action="sale_confirmed").exists())
        self.assertEqual(inv.check_integrity(), [])
        sale_confirmed.disconnect(dispatch_uid="t1")

    def test_no_installation_starts_warranty_immediately_and_machine_active(self):
        s = self.draft(install=False)
        _, invoice, units = svc.confirm_sale(s.pk, user=self.owner)
        u = units[0]; w = u.warranties.get()
        self.assertEqual((u.status, w.start_date, w.status), ("active", TODAY, "active"))
        self.assertEqual(invoice.status, "issued"); self.assertEqual(invoice.paid_amount, 0)

    def test_double_confirm_does_not_duplicate_anything(self):
        s = self.draft(); svc.confirm_sale(s.pk, user=self.owner)
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk, user=self.owner)
        self.assertEqual((self.stock(self.ro), Invoice.objects.count(), ROUnit.objects.count()), (4, 1, 1))

    def test_insufficient_stock_rolls_back_everything(self):
        s = self.draft(extra_filter=0, serials=("A", "B", "C", "D", "E", "F"), qty=6)
        with self.assertRaises(inv.StockError): svc.confirm_sale(s.pk, user=self.owner)
        s.refresh_from_db()
        self.assertEqual((s.status, self.stock(self.ro), Invoice.objects.count(), ROUnit.objects.count(), Warranty.objects.count(), StockTransaction.objects.filter(txn_type="sale_outward").count()),
                         ("draft", 5, 0, 0, 0, 0))
        self.assertEqual(Notification.objects.filter(title="RO purchase confirmed").count(), 0)

    def test_missing_serials_and_missing_model_and_bad_payment(self):
        s = self.draft(serials=())
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk)
        s = self.draft(serials=("Z1",), extra_filter=0)
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk, payment_amount=D("999999"), payment_method="cash")
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk, payment_amount=D("10"), payment_method="")
        Product.objects.filter(pk=self.ro.pk).update(ro_model=None)
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk)
        self.assertEqual((Invoice.objects.count(), self.stock(self.ro)), (0, 5))

    def test_serial_race_checked_at_confirm(self):
        s = self.draft()
        ms.register_unit(customer=self.cust2, ro_model=self.model, serial_number="SN-1", installation_address="x")   # taken after draft saved
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk)

    def test_multi_quantity_registers_each_machine(self):
        s = self.draft(qty=2, serials=("M-1", "M-2"), extra_filter=0)
        _, _, units = svc.confirm_sale(s.pk)
        self.assertEqual(sorted(u.serial_number for u in units), ["M-1", "M-2"]); self.assertEqual(len({u.unit_id for u in units}), 2)
        self.assertEqual(self.cust.ro_units.count(), 2)   # customer can own multiple machines

    def test_cancel_and_edit_rules(self):
        s = self.draft(); svc.cancel_sale(s.pk)
        with self.assertRaises(svc.SaleError): svc.confirm_sale(s.pk)
        s2 = self.draft(serials=("Q",)); svc.confirm_sale(s2.pk)
        with self.assertRaises(svc.SaleError): svc.cancel_sale(s2.pk)
        s2.refresh_from_db()
        with self.assertRaises(svc.SaleError): svc.save_sale(sale=s2, customer=self.cust, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(1), "discount": D(0), "serials": []}])


class BillingTests(Base):
    def invoice(self, **kw):
        return billing.create_issued_invoice(invoice_type="sale", customer=self.cust, invoice_date=TODAY, user=self.owner,
                                             lines=[{"description": "Item", "quantity": D(2), "unit_price": D("100"), "discount": D("10"), "tax_rate": D("18"), "item_type": "product"},
                                                    {"description": "Install", "quantity": 1, "unit_price": D("50"), "tax_rate": D("18"), "item_type": "charge"}], **kw)

    def test_totals_and_numbering(self):
        i = self.invoice()
        # item: 200-10=190 +34.20 ; charge 50 + 9 -> subtotal 200, disc 10, charges 50, tax 43.20, grand 283.20
        self.assertEqual((i.subtotal, i.discount_total, i.other_charges, i.tax_total, i.grand_total), (D("200.00"), D("10.00"), D("50.00"), D("43.20"), D("283.20")))
        self.assertRegex(i.invoice_number, r"^INV-\d{4}-0001$"); self.assertEqual(i.due_date, TODAY + timedelta(days=7))

    def test_issued_invoice_is_frozen(self):
        i = self.invoice()
        i.grand_total = D("1"); 
        with self.assertRaises(PermissionError): i.save()
        i.refresh_from_db(); i.customer_id = self.cust2.pk
        with self.assertRaises(PermissionError): i.save()
        i.refresh_from_db()
        with self.assertRaises(PermissionError): i.delete()
        with self.assertRaises(PermissionError): Invoice.objects.all().delete()
        it = i.items.first(); it.unit_price = 1
        with self.assertRaises(PermissionError): it.save()
        with self.assertRaises(PermissionError): it.delete()
        with self.assertRaises(PermissionError): InvoiceItem(invoice=i, description="late", unit_price=1).save()
        i.notes = "ok to change notes"; i.save()   # non-financial fields are fine

    def test_payments_rules(self):
        i = self.invoice()
        with self.assertRaises(billing.BillingError): billing.record_payment(i.pk, amount=D("300"), method="cash")
        with self.assertRaises(billing.BillingError): billing.record_payment(i.pk, amount=D("0"), method="cash")
        with self.assertRaises(billing.BillingError): billing.record_payment(i.pk, amount=D("10"), method="bitcoin")
        billing.record_payment(i.pk, amount=D("100"), method="upi", token="t1")
        with self.assertRaises(billing.BillingError): billing.record_payment(i.pk, amount=D("10"), method="upi", token="t1")
        i.refresh_from_db(); self.assertEqual((i.status, i.outstanding), ("partially_paid", D("183.20")))
        billing.record_payment(i.pk, amount=D("999"), method="cash", status="failed")     # failed: balance unchanged (amount cap only applies to successful)
        billing.record_payment(i.pk, amount=D("50"), method="mock_gateway", status="pending")
        i.refresh_from_db(); self.assertEqual(i.outstanding, D("183.20"))
        billing.record_payment(i.pk, amount=D("183.20"), method="cash")
        i.refresh_from_db(); self.assertEqual((i.status, i.outstanding, i.paid_amount), ("paid", 0, D("283.20")))
        with self.assertRaises(billing.BillingError): billing.record_payment(i.pk, amount=D("1"), method="cash")   # nothing outstanding
        self.assertEqual(Payment.objects.filter(status="success").count(), 2); self.assertRegex(Payment.objects.first().payment_number, r"^PAY-\d{4}-\d{4}$")

    def test_overdue(self):
        i = self.invoice(); Invoice.objects.filter(pk=i.pk).update(due_date=TODAY - timedelta(days=1))
        self.assertEqual(billing.mark_overdue_invoices(), 1)
        i.refresh_from_db(); self.assertEqual(i.status, "overdue")
        billing.record_payment(i.pk, amount=D("283.20"), method="cash"); i.refresh_from_db(); self.assertEqual(i.status, "paid")

    def test_pdf_print_and_access_control(self):
        s = self.draft(install=False); _, invoice, _ = svc.confirm_sale(s.pk)
        url = reverse("billing:invoice_pdf", args=[invoice.pk])
        self.assertEqual(self.client.get(url).status_code, 302)                         # anonymous -> login
        self.login("c@x.com")                                                           # owning customer
        r = self.client.get(url); self.assertEqual(r.status_code, 200); self.assertEqual(r["Content-Type"], "application/pdf"); self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertContains(self.client.get(reverse("billing:invoice_print", args=[invoice.pk])), invoice.invoice_number)
        self.client.logout(); self.login("c2@x.com")                                    # another customer
        self.assertEqual(self.client.get(url).status_code, 404); self.assertEqual(self.client.get(reverse("billing:invoice_print", args=[invoice.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("billing:invoice_detail", args=[invoice.pk])).status_code, 403)
        self.client.logout(); self.login()
        self.assertEqual(self.client.get(url).status_code, 200)


class MachineTests(Base):
    def unit(self, **kw):
        d = dict(customer=self.cust, ro_model=self.model, serial_number="s-100", installation_address="addr", purchase_date=TODAY)
        d.update(kw)
        return ms.register_unit(**d)

    def test_serial_unique_case_insensitive_and_normalised(self):
        u = self.unit(); self.assertEqual(u.serial_number, "S-100")
        with self.assertRaises(ms.MachineError): self.unit(serial_number=" S-100 ")
        with self.assertRaises(ms.MachineError): self.unit(serial_number="  ")
        self.assertRegex(u.unit_id, r"^AQU-UNIT-\d{4}$")

    def test_activation_starts_warranty_once(self):
        u = self.unit(status="pending_installation", start_warranty_now=False)
        w = u.warranties.get(); self.assertEqual(w.status, "not_started")
        d = date(2026, 3, 15)
        ms.activate_unit(u.pk, installation_date=d); ms.activate_unit(u.pk, installation_date=date(2026, 5, 1))
        u.refresh_from_db(); w.refresh_from_db()
        self.assertEqual((u.status, u.installation_date, w.start_date, w.end_date), ("active", d, d, date(2027, 3, 14)))
        self.assertEqual(u.history.filter(event="installed").count(), 1)

    def test_warranty_status_derivation(self):
        u = self.unit(status="active", installation_date=TODAY, start_warranty_now=True)
        w = u.warranties.get(); self.assertEqual(w.status, "active")
        w.end_date = TODAY + timedelta(days=10); self.assertEqual(w.status, "expiring_soon")
        w.end_date = TODAY - timedelta(days=1); self.assertEqual(w.status, "expired")
        w.is_voided = True; self.assertEqual(w.status, "voided")
        w.is_voided, w.start_date, w.end_date = False, None, None; self.assertEqual(w.status, "not_started")
        with self.assertRaises(ms.MachineError): ms.create_warranty(u, start_date=TODAY, end_date=TODAY - timedelta(days=5))

    def test_status_change_and_transfer_keep_history(self):
        u = self.unit(status="active", installation_date=TODAY)
        with self.assertRaises(ms.MachineError): ms.change_status(u.pk, "deactivated")               # reason required
        with self.assertRaises(ms.MachineError): ms.change_status(u.pk, "active", reason="x")        # same status
        ms.change_status(u.pk, "deactivated", reason="Customer moved abroad")
        ms.transfer_unit(u.pk, self.cust2, reason="Sold to neighbour")
        u.refresh_from_db(); self.assertEqual((u.status, u.customer_id), ("deactivated", self.cust2.pk))
        self.assertEqual(u.warranties.first().customer_id, self.cust2.pk)
        self.assertEqual([h.event for h in u.history.all()], ["transfer", "status_change", "registered"])
        with self.assertRaises(ms.MachineError): ms.transfer_unit(u.pk, self.cust2)
        self.cust.ro_units.count()

    def test_customer_verification(self):
        u = self.unit(source="customer", verification="pending")
        ms.verify_unit(u.pk, True); u.refresh_from_db(); self.assertEqual(u.verification_status, "verified")
        with self.assertRaises(ms.MachineError): ms.verify_unit(u.pk, True)
        u2 = self.unit(serial_number="S-200", source="customer", verification="pending"); ms.verify_unit(u2.pk, False)
        u2.refresh_from_db(); self.assertEqual((u2.verification_status, u2.status), ("rejected", "deactivated"))

    def test_views(self):
        self.login()
        u = self.unit()
        for n, a in (("unit_list", []), ("unit_create", []), ("unit_detail", [u.pk]), ("unit_edit", [u.pk])):
            self.assertEqual(self.client.get(reverse(f"machines:{n}", args=a)).status_code, 200, n)
        r = self.client.post(reverse("machines:unit_create"), {"customer": self.cust.pk, "ro_model": self.model.pk, "serial_number": "new-1", "status": "active", "installation_date": TODAY.isoformat(), "purchase_date": TODAY.isoformat()})
        n = ROUnit.objects.get(serial_number="NEW-1"); self.assertRedirects(r, reverse("machines:unit_detail", args=[n.pk]))
        self.assertEqual(n.warranties.get().status, "active"); self.assertEqual(n.installation_address, self.cust.full_address)
        self.assertContains(self.client.post(reverse("machines:unit_create"), {"customer": self.cust.pk, "ro_model": self.model.pk, "serial_number": "NEW-1"}), "already registered")
        self.assertContains(self.client.post(reverse("machines:unit_create"), {"customer": self.cust.pk, "ro_model": self.model.pk, "serial_number": "x", "status": "active"}), "needs an installation date")
        self.assertContains(self.client.post(reverse("machines:unit_create"), {"customer": self.cust.pk, "ro_model": self.model.pk, "serial_number": "y", "warranty_start": "2026-01-01", "warranty_end": "2025-01-01"}), "end date cannot be before")
        self.client.post(reverse("machines:unit_status", args=[u.pk]), {"status": "temporarily_inactive", "reason": "Away"}); u.refresh_from_db(); self.assertEqual(u.status, "temporarily_inactive")
        self.client.post(reverse("machines:unit_transfer", args=[u.pk]), {"customer": self.cust2.pk}); u.refresh_from_db(); self.assertEqual(u.customer_id, self.cust2.pk)
        self.assertContains(self.client.get(reverse("machines:unit_list"), {"q": "NEW-1", "status": "active"}), "NEW-1")
        self.assertEqual(self.client.get(reverse("machines:unit_list"), {"sort": "serial", "dir": "desc", "date_from": "2020-01-01"}).status_code, 200)

    def test_customer_and_technician_cannot_use_machine_admin(self):
        u = self.unit(); self.login("c@x.com")
        self.assertEqual(self.client.get(reverse("machines:unit_detail", args=[u.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("machines:unit_transfer", args=[u.pk]), {"customer": self.cust2.pk}).status_code, 403)
        u.refresh_from_db(); self.assertEqual(u.customer_id, self.cust.pk)


class SalesViewTests(Base):
    def post_sale(self, **kw):
        d = {"customer": self.cust.pk, "sale_date": TODAY.isoformat(), "installation_charges": "500", "delivery_charges": "100", "include_installation": "on",
             "product": [self.ro.pk, self.filt.pk, ""], "quantity": ["1", "2", ""], "unit_price": ["1", "1", ""], "discount": ["0", "0", "0"], "tax_rate": ["0", "0", ""], "serials": ["sn-9", "", ""]}
        d.update(kw)
        return self.client.post(reverse("sales:sale_create"), d)

    def test_full_flow_via_views_ignores_tampered_prices(self):
        self.login()
        r = self.post_sale()   # client sends unit_price=1 / tax 0 -> must be ignored
        s = Sale.objects.get(); self.assertRedirects(r, reverse("sales:sale_detail", args=[s.pk]))
        self.assertEqual(s.grand_total, D("12980.00"))
        self.assertContains(self.client.get(reverse("sales:sale_detail", args=[s.pk])), "Confirm sale")
        r = self.client.post(reverse("sales:sale_confirm", args=[s.pk]), {"payment_amount": "2980", "payment_method": "upi", "token": "tk"})
        s.refresh_from_db(); self.assertEqual(s.status, "confirmed")
        self.assertEqual(s.invoice.outstanding, D("10000.00")); self.assertEqual(ROUnit.objects.get().serial_number, "SN-9")
        self.client.post(reverse("sales:sale_confirm", args=[s.pk]), {"payment_amount": "0"}); self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(self.client.get(reverse("sales:sale_edit", args=[s.pk])).status_code, 302)
        d = self.client.get(reverse("sales:sale_detail", args=[s.pk])); self.assertContains(d, "SN-9"); self.assertContains(d, "AQU-UNIT-")
        self.assertContains(self.client.get(reverse("sales:sale_list"), {"q": "Cust", "status": "confirmed", "payment": "partially_paid"}), s.sale_number)
        pdf = self.client.get(reverse("billing:invoice_pdf", args=[s.invoice.pk])); self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertContains(self.client.get(reverse("billing:invoice_list"), {"q": s.invoice.invoice_number}), s.invoice.invoice_number)
        self.client.post(reverse("billing:invoice_payment", args=[s.invoice.pk]), {"amount": "10000", "method": "cash", "payment_date": TODAY.isoformat(), "token": "zz"})
        s.invoice.refresh_from_db(); self.assertEqual(s.invoice.status, "paid")
        self.assertEqual(inv.check_integrity(), [])

    def test_form_validation_errors(self):
        self.login()
        for kw, msg in (({"customer": ""}, "active customer"), ({"sale_date": "2999-01-01"}, "future"), ({"quantity": ["0", "2", ""]}, "greater than zero"), ({"quantity": ["x", "2", ""]}, "valid number"),
                        ({"discount": ["-5", "0", "0"]}, "negative"), ({"installation_charges": "-1"}, "negative"), ({"product": ["", "", ""], "quantity": ["", "", ""]}, "at least one product"),
                        ({"product": [self.filt.pk, self.filt.pk, ""]}, "only once"), ({"serials": ["a,b", "", ""]}, "more serial numbers")):
            self.assertContains(self.post_sale(**kw), msg, msg_prefix=str(kw))
        self.assertEqual(Sale.objects.count(), 0)

    def test_rbac(self):
        s = self.draft()
        self.login("c@x.com")
        for n in ("sale_list", "sale_create"):
            self.assertEqual(self.client.get(reverse(f"sales:{n}")).status_code, 403)
        self.assertEqual(self.client.post(reverse("sales:sale_confirm", args=[s.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("billing:invoice_payment", args=[1])).status_code, 403)
        s.refresh_from_db(); self.assertEqual(s.status, "draft")

    def test_product_master_requires_ro_model_for_complete_unit(self):
        self.login()
        base = {"name": "New RO", "category": self.ro.category_id, "product_type": "complete_unit", "unit": self.ro.unit_id, "purchase_price": "1", "selling_price": "2", "tax_rate": "18"}
        self.assertContains(self.client.post(reverse("masters:product_create"), base), "Select the RO model")
        self.assertEqual(self.client.post(reverse("masters:product_create"), {**base, "ro_model": self.model.pk}).status_code, 302)
        self.assertContains(self.client.post(reverse("masters:product_create"), {**base, "name": "F", "product_type": "filter", "ro_model": self.model.pk}), "only to complete RO units")

    def test_dashboard_shows_sales_numbers(self):
        s = self.draft(install=False); svc.confirm_sale(s.pk, payment_amount=D("1000"), payment_method="cash")
        self.login(); r = self.client.get(reverse("core:admin_dashboard"))
        self.assertContains(r, "₹12,980.00"); self.assertContains(r, "₹11,980.00"); self.assertContains(r, s.sale_number)
