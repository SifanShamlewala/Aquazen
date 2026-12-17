from datetime import date
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.services import create_user
from audit.models import AuditLog
from core.numbering import next_number
from inventory import services as svc
from inventory.models import Purchase, StockAdjustment, StockTransaction, SupplierPayment
from inventory.services import StockError
from masters.models import Product, ProductCategory, Supplier, Unit
from notifications.models import Notification

PW = "project123"


class Base(TestCase):
    def setUp(self):
        self.owner = create_user(username="sifan", email="sifan@x.com", password=PW, role_code="owner", full_name="Sifan", mobile="9000000001")
        self.tech = create_user(username="tech1", email="t1@x.com", password=PW, role_code="technician", full_name="Tech", mobile="9000000002")
        self.cat, self.unit = ProductCategory.objects.create(name="Filters"), Unit.objects.create(name="Piece")
        self.sup = Supplier.objects.create(name="Sup A")
        self.p1 = self.prod("Filter A", "PRD-A", stock=0)
        self.p2 = self.prod("Filter B", "PRD-B", stock=0)

    def prod(self, name, code, stock=0, min_=5):
        return Product.objects.create(name=name, code=code, category=self.cat, unit=self.unit, product_type="filter", purchase_price=100, selling_price=150,
                                      tax_rate=18, opening_stock=0, current_stock=stock, min_stock_level=min_)

    def login(self):
        self.client.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW})

    def purchase(self, qty1=10, qty2=5, invoice=""):
        items = [{"product": self.p1, "quantity": D(qty1), "unit_price": D("100"), "discount": D("50"), "tax_rate": D("18")},
                 {"product": self.p2, "quantity": D(qty2), "unit_price": D("200"), "discount": D("0"), "tax_rate": D("12")}]
        return svc.save_purchase(supplier=self.sup, purchase_date=date.today(), supplier_invoice_number=invoice, items=items, user=self.owner)

    def stock(self, p):
        p.refresh_from_db()
        return p.current_stock


class LedgerTests(Base):
    def test_post_in_out_balances_and_negative_blocked(self):
        t1 = svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("10"))
        t2 = svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("4"))
        self.assertEqual((t1.previous_balance, t1.new_balance, t2.previous_balance, t2.new_balance), (0, 10, 10, 6))
        self.assertEqual(self.stock(self.p1), 6)
        with self.assertRaises(StockError): svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("7"))
        self.assertEqual(self.stock(self.p1), 6)  # unchanged after failure
        self.assertEqual(StockTransaction.objects.count(), 2)
        for bad in ({"qty_in": 0, "qty_out": 0}, {"qty_in": 1, "qty_out": 1}, {"qty_in": -1}):
            with self.assertRaises(StockError): svc.post_stock(self.p1.pk, txn_type="stock_adjustment", **bad)

    def test_idempotency_prevents_duplicate(self):
        for _ in range(3):
            svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("5"), idempotency_key="k1")
        self.assertEqual(self.stock(self.p1), 5); self.assertEqual(StockTransaction.objects.count(), 1)

    def test_ledger_immutable_and_integrity(self):
        t = svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("5"))
        with self.assertRaises(PermissionError): t.save()
        with self.assertRaises(PermissionError): t.delete()
        with self.assertRaises(PermissionError): StockTransaction.objects.all().update(qty_in=99)
        with self.assertRaises(PermissionError): StockTransaction.objects.all().delete()
        self.assertEqual(svc.check_integrity(), [])
        Product.objects.filter(pk=self.p1.pk).update(current_stock=99)
        self.assertEqual([b[0] for b in svc.check_integrity()], ["PRD-A"])

    def test_db_rejects_negative_stock(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=self.p1.pk).update(current_stock=-1)

    def test_low_stock_notification_once_on_crossing(self):
        svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("8"))
        svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("2"))   # 6 > min 5 : no alert
        self.assertFalse(Notification.objects.filter(notif_type="low_stock").exists())
        svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("2"))   # 4 <= 5 : crossed
        svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("1"))   # already low : no new alert
        self.assertEqual(Notification.objects.filter(notif_type="low_stock", user=self.owner).count(), 1)
        self.assertIn(self.p1.pk, [p.pk for p in svc.low_stock_products()])

    def test_opening_ledger_record(self):
        p = Product.objects.create(name="Open", code="PRD-O", category=self.cat, unit=self.unit, product_type="filter", opening_stock=7, current_stock=7)
        svc.record_opening(p); svc.record_opening(p)
        self.assertEqual(StockTransaction.objects.filter(product=p, txn_type="opening").count(), 1)
        self.assertEqual(svc.sync_opening_ledger(), 0)
        self.assertEqual([b for b in svc.check_integrity() if b[0] == "PRD-O"], [])


class ReservationTests(Base):
    def test_reserve_issue_release(self):
        svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("10"))
        r = svc.reserve(self.p1, D("6"), reference_type="job", reference_id=1, reference_number="JOB-1")
        self.assertEqual(svc.available_stock(self.p1), 4); self.assertEqual(self.stock(self.p1), 10)  # reserved != issued
        with self.assertRaises(StockError): svc.reserve(self.p1, D("5"), reference_type="job", reference_id=2)
        with self.assertRaises(StockError): svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("5"))  # cannot take reserved stock
        t = svc.issue_reservation(r, txn_type="repair_consumption")
        t2 = svc.issue_reservation(r, txn_type="repair_consumption")  # idempotent: no double deduction
        self.assertEqual(t.pk, t2.pk); self.assertEqual(self.stock(self.p1), 4); self.assertEqual(svc.reserved_qty(self.p1.pk), 0)
        r2 = svc.reserve(self.p1, D("3"), reference_type="job", reference_id=3)
        svc.release_reservation(r2); self.assertEqual(svc.available_stock(self.p1), 4)
        with self.assertRaises(StockError): svc.issue_reservation(r2, txn_type="repair_consumption")


class PurchaseTests(Base):
    def test_totals_computed_on_backend(self):
        p = self.purchase()
        # A: 10x100=1000, disc 50 -> 950, tax 18% = 171 -> 1121 ; B: 5x200=1000, tax 12% = 120 -> 1120
        self.assertEqual((p.subtotal, p.discount_total, p.tax_total, p.grand_total), (D("2000.00"), D("50.00"), D("291.00"), D("2241.00")))
        self.assertEqual(sorted(i.line_total for i in p.items.all()), [D("1120.00"), D("1121.00")])
        self.assertRegex(p.purchase_number, r"^PUR-\d{4}-0001$")

    def test_discount_cannot_exceed_line(self):
        with self.assertRaises(StockError):
            svc.save_purchase(supplier=self.sup, purchase_date=date.today(), items=[{"product": self.p1, "quantity": D(1), "unit_price": D(10), "discount": D(11), "tax_rate": D(0)}])

    def test_confirm_posts_stock_once_and_locks(self):
        p = self.purchase()
        self.assertEqual(self.stock(self.p1), 0)  # draft: no stock
        svc.confirm_purchase(p.pk, self.owner)
        self.assertEqual((self.stock(self.p1), self.stock(self.p2)), (10, 5))
        with self.assertRaises(StockError): svc.confirm_purchase(p.pk, self.owner)
        self.assertEqual(self.stock(self.p1), 10)
        p.refresh_from_db(); self.assertTrue(p.stock_posted)
        with self.assertRaises(StockError):  # edit/reopen cannot duplicate inward
            svc.save_purchase(purchase=p, supplier=self.sup, purchase_date=date.today(), items=[{"product": self.p1, "quantity": D(1), "unit_price": D(1), "discount": D(0), "tax_rate": D(0)}])
        self.assertEqual(StockTransaction.objects.filter(txn_type="purchase_inward").count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="purchase_confirmed").exists())
        self.assertTrue(Notification.objects.filter(notif_type="purchase").exists())

    def test_edit_draft_replaces_items_and_cancel_keeps_number(self):
        p = self.purchase()
        svc.save_purchase(purchase=p, supplier=self.sup, purchase_date=date.today(), items=[{"product": self.p1, "quantity": D(2), "unit_price": D(100), "discount": D(0), "tax_rate": D(0)}])
        p.refresh_from_db(); self.assertEqual((p.items.count(), p.grand_total), (1, D("200.00")))
        svc.cancel_purchase(p.pk)
        p2 = self.purchase(); self.assertTrue(p2.purchase_number.endswith("0002"))
        with self.assertRaises(StockError): svc.confirm_purchase(p.pk)

    def test_duplicate_product_and_invoice_rules(self):
        it = {"product": self.p1, "quantity": D(1), "unit_price": D(1), "discount": D(0), "tax_rate": D(0)}
        with self.assertRaises(StockError): svc.save_purchase(supplier=self.sup, purchase_date=date.today(), items=[it, dict(it)])
        with self.assertRaises(StockError): svc.save_purchase(supplier=self.sup, purchase_date=date.today(), items=[])
        self.purchase(invoice="INV-9")
        with self.assertRaises(StockError): self.purchase(invoice="inv-9")

    def test_payments(self):
        p = self.purchase(); svc.confirm_purchase(p.pk)
        with self.assertRaises(StockError): svc.record_supplier_payment(p.pk, amount=D("3000"), method="cash", payment_date=date.today())
        with self.assertRaises(StockError): svc.record_supplier_payment(p.pk, amount=D("0"), method="cash", payment_date=date.today())
        svc.record_supplier_payment(p.pk, amount=D("1000"), method="cash", payment_date=date.today(), token="t1")
        p.refresh_from_db(); self.assertEqual((p.payment_status, p.balance), ("partial", D("1241.00")))
        with self.assertRaises(StockError): svc.record_supplier_payment(p.pk, amount=D("1"), method="cash", payment_date=date.today(), token="t1")  # duplicate submit
        svc.record_supplier_payment(p.pk, amount=D("1241"), method="upi", payment_date=date.today())
        p.refresh_from_db(); self.assertEqual((p.payment_status, p.balance), ("paid", 0))
        self.assertEqual(svc.supplier_outstanding(self.sup), 0)
        d = self.purchase()
        with self.assertRaises(StockError): svc.record_supplier_payment(d.pk, amount=D("1"), method="cash", payment_date=date.today())  # draft

    def test_returns(self):
        p = self.purchase(); svc.confirm_purchase(p.pk)
        item = p.items.get(product=self.p1)
        with self.assertRaises(StockError): svc.create_purchase_return(p.pk, quantities={item.pk: D("11")}, return_date=date.today())
        with self.assertRaises(StockError): svc.create_purchase_return(p.pk, quantities={}, return_date=date.today())
        r = svc.create_purchase_return(p.pk, quantities={item.pk: D("4")}, return_date=date.today())
        self.assertEqual(self.stock(self.p1), 6); self.assertEqual(r.total_amount, D("448.40"))  # 1121 * 4/10
        p.refresh_from_db(); self.assertEqual((p.returned_amount, p.balance), (D("448.40"), D("1792.60")))
        t = StockTransaction.objects.get(txn_type="supplier_return"); self.assertEqual((t.reference_type, t.reference_id), ("purchase", p.pk))
        with self.assertRaises(StockError): svc.create_purchase_return(p.pk, quantities={item.pk: D("7")}, return_date=date.today())  # only 6 left
        # stock sold out -> cannot return
        svc.post_stock(self.p1.pk, txn_type="sale_outward", qty_out=D("6"))
        with self.assertRaises(StockError): svc.create_purchase_return(p.pk, quantities={item.pk: D("1")}, return_date=date.today())
        self.assertEqual(StockTransaction.objects.filter(txn_type="supplier_return").count(), 1)  # failed return rolled back fully
        self.assertEqual(p.returns.count(), 1)

    def test_pay_then_return_status(self):
        p = self.purchase(); svc.confirm_purchase(p.pk)
        svc.record_supplier_payment(p.pk, amount=D("2241"), method="cash", payment_date=date.today())
        svc.create_purchase_return(p.pk, quantities={p.items.get(product=self.p2).pk: D("5")}, return_date=date.today())
        p.refresh_from_db(); self.assertEqual(p.payment_status, "paid"); self.assertLess(p.balance, 0)  # supplier credit


class AdjustmentTests(Base):
    def adj(self, t, items, reason="r"):
        return svc.create_adjustment(adj_type=t, adj_date=date.today(), reason=reason, items=items, user=self.owner)

    def test_rules(self):
        svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("10"))
        a = self.adj("damaged", [{"product": self.p1, "direction": "out", "quantity": D("3")}])
        self.assertEqual(self.stock(self.p1), 7); self.assertRegex(a.adjustment_number, r"^ADJ-\d{4}-0001$")
        self.assertEqual(StockTransaction.objects.get(txn_type="damaged").reference_number, a.adjustment_number)
        with self.assertRaises(StockError): self.adj("damaged", [{"product": self.p1, "direction": "in", "quantity": D("1")}])
        with self.assertRaises(StockError): self.adj("customer_return", [{"product": self.p1, "direction": "out", "quantity": D("1")}])
        with self.assertRaises(StockError): self.adj("adjustment", [{"product": self.p1, "direction": "out", "quantity": D("99")}])
        with self.assertRaises(StockError): self.adj("adjustment", [{"product": self.p1, "direction": "in", "quantity": D("1")}], reason=" ")
        self.adj("correction", [{"product": self.p1, "direction": "in", "quantity": D("2")}]); self.assertEqual(self.stock(self.p1), 9)
        self.adj("customer_return", [{"product": self.p2, "direction": "in", "quantity": D("1")}]); self.assertEqual(self.stock(self.p2), 1)
        self.assertEqual(svc.check_integrity(), [])

    def test_failed_adjustment_is_atomic(self):
        svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("5"))
        with self.assertRaises(StockError):
            self.adj("adjustment", [{"product": self.p1, "direction": "out", "quantity": D("2")}, {"product": self.p2, "direction": "out", "quantity": D("1")}])
        self.assertEqual(self.stock(self.p1), 5); self.assertEqual(StockAdjustment.objects.count(), 0)


class ViewTests(Base):
    def post_purchase(self, **kw):
        d = {"supplier": self.sup.pk, "purchase_date": date.today().isoformat(), "supplier_invoice_number": "", "remarks": "",
             "product": [self.p1.pk, self.p2.pk, ""], "quantity": ["10", "5", ""], "unit_price": ["100", "200", ""], "discount": ["50", "0", "0"], "tax_rate": ["18", "12", ""]}
        d.update(kw)
        return self.client.post(reverse("inventory:purchase_create"), d)

    def test_pages_render_and_rbac(self):
        self.login()
        for n in ("inventory_dashboard", "ledger", "purchase_list", "purchase_create", "adjustment_list", "adjustment_create"):
            self.assertEqual(self.client.get(reverse(f"inventory:{n}")).status_code, 200, n)
        self.client.logout(); self.client.post(reverse("accounts:login"), {"identifier": "tech1", "password": PW})
        for n in ("inventory_dashboard", "ledger", "purchase_list", "purchase_create", "adjustment_create"):
            self.assertEqual(self.client.get(reverse(f"inventory:{n}")).status_code, 403, n)
        p = self.purchase()
        for n in ("purchase_confirm", "purchase_cancel", "purchase_payment", "purchase_return"):
            self.assertEqual(self.client.post(reverse(f"inventory:{n}", args=[p.pk])).status_code, 403)
        self.assertEqual(self.stock(self.p1), 0)

    def test_full_purchase_flow_via_views(self):
        self.login()
        r = self.post_purchase()
        p = Purchase.objects.get(); self.assertRedirects(r, reverse("inventory:purchase_detail", args=[p.pk]))
        self.assertEqual(p.grand_total, D("2241.00"))
        self.assertContains(self.client.get(reverse("inventory:purchase_detail", args=[p.pk])), "Confirm purchase")
        self.client.post(reverse("inventory:purchase_confirm", args=[p.pk])); self.client.post(reverse("inventory:purchase_confirm", args=[p.pk]))
        self.assertEqual(self.stock(self.p1), 10)
        self.assertEqual(self.client.get(reverse("inventory:purchase_edit", args=[p.pk])).status_code, 302)
        self.client.post(reverse("inventory:purchase_payment", args=[p.pk]), {"amount": "500", "method": "cash", "payment_date": date.today().isoformat(), "token": "abc"})
        self.client.post(reverse("inventory:purchase_payment", args=[p.pk]), {"amount": "500", "method": "cash", "payment_date": date.today().isoformat(), "token": "abc"})
        self.assertEqual(SupplierPayment.objects.count(), 1)
        item = p.items.get(product=self.p1)
        r = self.client.post(reverse("inventory:purchase_return", args=[p.pk]), {f"qty_{item.pk}": "2", "return_date": date.today().isoformat()})
        self.assertRedirects(r, reverse("inventory:purchase_detail", args=[p.pk])); self.assertEqual(self.stock(self.p1), 8)
        self.assertContains(self.client.get(reverse("inventory:ledger"), {"q": p.purchase_number}), "Purchase Inward")
        self.assertContains(self.client.get(reverse("masters:supplier_detail", args=[self.sup.pk])), p.purchase_number)
        self.assertEqual(svc.check_integrity(), [])

    def test_validation_errors(self):
        self.login()
        for kw, msg in (({"quantity": ["0", "5", ""]}, "greater than zero"), ({"quantity": ["abc", "5", ""]}, "valid number"), ({"unit_price": ["-1", "200", ""]}, "negative"),
                        ({"tax_rate": ["150", "12", ""]}, "too large"), ({"supplier": ""}, "active supplier"), ({"purchase_date": "2999-01-01"}, "future"),
                        ({"discount": ["5000", "0", "0"]}, "discount cannot exceed"), ({"product": ["", "", ""], "quantity": ["", "", ""], "unit_price": ["", "", ""]}, "at least one product"),
                        ({"product": [self.p1.pk, self.p1.pk, ""]}, "only once")):
            r = self.post_purchase(**kw)
            self.assertContains(r, msg, msg_prefix=str(kw))
        self.assertEqual(Purchase.objects.count(), 0)

    def test_edit_draft_via_view(self):
        self.login()
        p = self.purchase()
        r = self.client.post(reverse("inventory:purchase_edit", args=[p.pk]), {"supplier": self.sup.pk, "purchase_date": date.today().isoformat(), "product": [self.p2.pk], "quantity": ["3"], "unit_price": ["10"], "discount": ["0"], "tax_rate": ["0"]})
        p.refresh_from_db(); self.assertEqual((p.items.count(), p.grand_total), (1, D("30.00")))

    def test_adjustment_view_and_dashboard(self):
        self.login()
        svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("10"))
        r = self.client.post(reverse("inventory:adjustment_create"), {"adj_type": "damaged", "adj_date": date.today().isoformat(), "reason": "Broken in transit", "product": [self.p1.pk], "direction": ["out"], "quantity": ["8"]})
        self.assertEqual(self.stock(self.p1), 2)
        a = StockAdjustment.objects.get(); self.assertRedirects(r, reverse("inventory:adjustment_detail", args=[a.pk]))
        self.assertContains(self.client.post(reverse("inventory:adjustment_create"), {"adj_type": "damaged", "adj_date": date.today().isoformat(), "reason": "x", "product": [self.p1.pk], "direction": ["out"], "quantity": ["50"]}), "Insufficient stock")
        r = self.client.get(reverse("inventory:inventory_dashboard"), {"category": self.cat.pk, "q": "Filter A"})
        self.assertContains(r, "PRD-A"); self.assertNotContains(r, "PRD-B")
        self.assertEqual(self.client.get(reverse("inventory:inventory_dashboard"), {"supplier": self.sup.pk}).status_code, 200)

    def test_new_product_gets_opening_ledger_via_master(self):
        self.login()
        self.client.post(reverse("masters:product_create"), {"name": "New", "category": self.cat.pk, "product_type": "filter", "unit": self.unit.pk, "purchase_price": "1", "selling_price": "2",
                                                            "tax_rate": "0", "opening_stock": "9", "min_stock_level": "1", "reorder_level": "2"})
        p = Product.objects.get(name="New")
        self.assertEqual(StockTransaction.objects.get(product=p).new_balance, 9); self.assertEqual(svc.check_integrity(), [])

    def test_ledger_filters_and_sidebar(self):
        self.login(); svc.post_stock(self.p1.pk, txn_type="purchase_inward", qty_in=D("3"))
        r = self.client.get(reverse("inventory:ledger"), {"type": "purchase_inward", "product": self.p1.pk, "date_from": "2020-01-01", "sort": "number", "dir": "desc"})
        self.assertContains(r, "PRD-A")
        self.assertContains(self.client.get(reverse("inventory:ledger"), {"type": "damaged"}), "No stock transactions")
        self.assertContains(self.client.get(reverse("core:admin_dashboard")), reverse("inventory:purchase_list"))
