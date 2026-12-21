from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from audit.models import AuditLog
from billing import gateway
from billing import services as b
from billing.models import CreditNote, Invoice, Payment, PaymentTransaction
from core.testing import TODAY, AquaBase
from notifications.models import Notification
from service import services as svc


class BillBase(AquaBase):
    def paid_job(self, parts=(), coverage_paid=True, jtype="repair"):
        u = self.unit(f"SN-{Invoice.objects.count()}-{len(parts)}-{coverage_paid}")
        return self.completed_job(u, jtype, parts=parts, services=self.svc_repair, coverage_paid=coverage_paid)

    def bill(self, job=None, **kw):
        job = job or self.paid_job(parts=[(self.memb, 2, ""), (self.filt, 1, "")])
        return b.create_service_invoice(job.pk, user=self.owner, **kw)

    def open_invoice(self, amount=D("1000")):
        return b.create_issued_invoice(invoice_type="sale", customer=self.cust, invoice_date=TODAY, lines=[{"description": "Item", "quantity": 1, "unit_price": amount, "tax_rate": 0, "item_type": "product"}], user=self.owner)


class ServiceInvoiceTests(BillBase):
    def test_lines_prices_and_totals_from_masters(self):
        job = self.paid_job(parts=[(self.memb, 2, ""), (self.filt, 1, "")])
        inv = b.create_service_invoice(job.pk, user=self.owner)
        # service 350 @18% ; membrane 2x900 @18% ; filter 200 @18% -> subtotal 2350, tax 423
        self.assertEqual((inv.subtotal, inv.tax_total, inv.grand_total, inv.invoice_type), (D("2350.00"), D("423.00"), D("2773.00"), "service"))
        self.assertEqual((inv.service_job_id, inv.ro_unit_id, inv.status, inv.customer_id), (job.pk, job.ro_unit_id, "issued", job.customer_id))
        self.assertEqual(sorted(i.item_type for i in inv.items.all()), ["service", "spare_part", "spare_part"]); self.assertIn(job.job_number, inv.notes)

    def test_rules(self):
        job = self.paid_job(parts=[(self.filt, 1, "")]); inv = b.create_service_invoice(job.pk)
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk)                              # one live bill per job
        unit = self.unit("SN-X"); req = svc.create_request(customer=self.cust, ro_unit=unit, request_type="inspection", description="x"); svc.decide_coverage(req.pk, "paid") if req.coverage == "pending" else None
        j2 = svc.create_job(job_type="inspection", customer=self.cust, ro_unit=unit, technician=self.tech, scheduled_date=TODAY, service_request=req)
        with self.assertRaises(b.BillingError): b.create_service_invoice(j2.pk)                                # not completed
        inst = self.completed_job(self.unit("SN-I", status="pending_installation", installation_date=None, start_warranty_now=False), "installation", services=self.svc_inst) if False else None

    def test_price_adjustment_needs_reason_and_is_audited(self):
        job = self.paid_job(parts=[(self.filt, 1, "")])
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk, overrides={f"svc:{self.svc_repair.pk}": D("300")})
        inv = b.create_service_invoice(job.pk, overrides={f"svc:{self.svc_repair.pk}": D("300")}, reason="Loyal customer")
        self.assertEqual(inv.items.get(item_type="service").unit_price, D("300.00"))
        e = AuditLog.objects.get(action="invoice_price_adjusted"); self.assertEqual((e.updated_values["adjustments"][0]["from"], e.updated_values["adjustments"][0]["to"], e.remarks), ("350.00", "300.00", "Loyal customer"))

    def test_discount_additional_charge_validation(self):
        job = self.paid_job(parts=[(self.filt, 1, "")])
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk, discounts={f"svc:{self.svc_repair.pk}": D("9999")})
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk, extra_amount=D("100"), extra_description=" ")
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk, extra_amount=D("-1"), extra_description="x")
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk, overrides={f"svc:{self.svc_repair.pk}": D("-5")}, reason="x")
        inv = b.create_service_invoice(job.pk, extra_amount=D("100"), extra_description="Visit charge", discounts={f"svc:{self.svc_repair.pk}": D("50")})
        # 350-50=300 +54 ; filter 200+36 ; charge 100+18 -> 708
        self.assertEqual(inv.grand_total, D("708.00")); self.assertEqual(inv.other_charges, D("100.00"))
        self.assertEqual(Invoice.objects.filter(service_job=job).exclude(status="cancelled").count(), 1)

    def test_warranty_job_is_zero_charge_and_paid(self):
        u = self.unit("SN-W"); job = self.completed_job(u, "repair", parts=[(self.memb, 1, "")], services=self.svc_repair, coverage_paid=False)
        self.assertEqual(job.coverage, "warranty")
        inv = b.create_service_invoice(job.pk)
        self.assertEqual((inv.grand_total, inv.status, inv.outstanding), (D("0.00"), "paid", 0)); self.assertIn("Warranty", inv.notes)
        self.assertTrue(all("warranty" in i.description for i in inv.items.all())); self.assertEqual(inv.subtotal, D("1250.00")); self.assertEqual(inv.discount_total, D("1250.00"))
        extra = b.create_service_invoice(self.completed_job(self.unit("SN-W2"), "repair", services=self.svc_repair, coverage_paid=False).pk, extra_amount=D("100"), extra_description="Travel")
        self.assertEqual(extra.grand_total, D("118.00"))        # extras remain billable on a warranty job

    def test_installation_jobs_not_billed_separately(self):
        u = self.unit("SN-IN", status="pending_installation", installation_date=None, start_warranty_now=False)
        req = svc.create_request(customer=self.cust, ro_unit=u, request_type="installation", description="inst", status="approved", user=self.owner)
        job = svc.create_job(job_type="installation", customer=self.cust, ro_unit=u, technician=self.tech, scheduled_date=TODAY, service_request=req)
        svc.technician_action(job.pk, self.tech, "accept"); svc.technician_action(job.pk, self.tech, "start")
        svc.save_work(job.pk, self.tech, inspection_notes="", diagnosis="", work_performed="w", service_notes="", completion_remarks="c", service_ids=[self.svc_inst.pk]); svc.record_confirmation(job.pk, self.tech, mode="confirmed", name="x")
        svc.submit_for_review(job.pk, self.tech); svc.complete_job(job.pk)
        with self.assertRaises(b.BillingError): b.create_service_invoice(job.pk)

    def test_cancel_and_reissue_controlled(self):
        inv = self.bill()
        with self.assertRaises(b.BillingError): b.cancel_invoice(inv.pk, " ")
        b.record_payment(inv.pk, amount=D("100"), method="cash")
        with self.assertRaises(b.BillingError): b.cancel_invoice(inv.pk, "mistake")                           # money already received
        inv2 = self.bill(job=self.paid_job(parts=[(self.filt, 1, "")])); b.cancel_invoice(inv2.pk, "Wrong customer"); inv2.refresh_from_db()
        self.assertEqual(inv2.status, "cancelled"); self.assertIn("CANCELLED", inv2.notes)
        again = b.create_service_invoice(inv2.service_job_id); self.assertNotEqual(again.invoice_number, inv2.invoice_number)   # reissue gets a NEW number
        with self.assertRaises(b.BillingError): b.cancel_invoice(inv2.pk, "twice")
        sale_inv = self.open_invoice()
        with self.assertRaises(b.BillingError): b.cancel_invoice(sale_inv.pk, "no")                             # sales invoices: credit note only
        with self.assertRaises(PermissionError): inv.delete()

    def test_credit_notes(self):
        inv = self.open_invoice(D("1000"))
        for kw in ({"amount": 0, "reason": "x"}, {"amount": 50, "reason": " "}, {"amount": 2000, "reason": "x"}):
            with self.assertRaises(b.BillingError): b.issue_credit_note(inv.pk, **kw)
        cn = b.issue_credit_note(inv.pk, D("200"), "Damaged item returned", self.owner); inv.refresh_from_db()
        self.assertEqual((inv.adjustment_amount, inv.outstanding, inv.status), (D("200.00"), D("800.00"), "issued")); self.assertRegex(cn.credit_note_number, r"^CN-\d{4}-\d{4}$")
        with self.assertRaises(b.BillingError): b.issue_credit_note(inv.pk, D("900"), "too much")
        b.record_payment(inv.pk, amount=D("800"), method="cash"); inv.refresh_from_db(); self.assertEqual((inv.status, inv.outstanding), ("paid", 0))
        b.issue_credit_note(inv.pk, D("800"), "Full refund due"); inv.refresh_from_db(); self.assertEqual((inv.adjustment_amount, inv.outstanding), (D("1000.00"), 0))
        self.assertEqual(CreditNote.objects.count(), 2); self.assertTrue(AuditLog.objects.filter(action="credit_note_issued").exists())

    def test_outstanding_formula(self):
        inv = self.open_invoice(D("1000")); b.issue_credit_note(inv.pk, D("100"), "disc"); b.record_payment(inv.pk, amount=D("300"), method="upi")
        b.record_payment(inv.pk, amount=D("50"), method="cash", status="failed"); inv.refresh_from_db()
        self.assertEqual(inv.outstanding, inv.grand_total - D("300") - inv.adjustment_amount); self.assertEqual(inv.outstanding, D("600.00"))


class GatewayTests(BillBase):
    def test_module_is_a_pure_simulation(self):
        r = gateway.process(D("10"), "success"); self.assertTrue(r["reference"].startswith("MG-")); self.assertTrue(r["response"]["simulation"])
        self.assertNotEqual(gateway.process(D("10"), "success")["reference"], r["reference"])
        with self.assertRaises(ValueError): gateway.process(D("10"), "bogus")

    def test_success_failed_pending_scenarios(self):
        inv = self.open_invoice(D("1000"))
        ok = b.gateway_payment(inv.pk, amount=D("400"), scenario="success", user=self.cuser); inv.refresh_from_db()
        self.assertEqual((ok.status, ok.method, inv.paid_amount, inv.status), ("success", "mock_gateway", D("400.00"), "partially_paid"))
        self.assertTrue(ok.receipt_number.startswith("RCT-")); self.assertTrue(ok.transaction_reference.startswith("MG-")); self.assertEqual(ok.transactions.get().reference, ok.transaction_reference)
        bad = b.gateway_payment(inv.pk, amount=D("300"), scenario="failed", user=self.cuser); inv.refresh_from_db()
        self.assertEqual((bad.status, bad.receipt_number, inv.paid_amount, inv.outstanding), ("failed", None, D("400.00"), D("600.00")))         # failure never reduces the balance
        pend = b.gateway_payment(inv.pk, amount=D("200"), scenario="pending", user=self.cuser); inv.refresh_from_db()
        self.assertEqual((pend.status, inv.paid_amount, inv.outstanding), ("pending", D("400.00"), D("600.00")))
        with self.assertRaises(b.BillingError): b.gateway_payment(inv.pk, amount=D("100"), scenario="success")                                   # pending exists -> no duplicate processing
        self.assertEqual(Payment.objects.count(), 3); self.assertEqual(len({p.payment_number for p in Payment.objects.all()}), 3)

    def test_resolve_pending(self):
        inv = self.open_invoice(D("500")); p = b.gateway_payment(inv.pk, amount=D("500"), scenario="pending")
        with self.assertRaises(b.BillingError): b.resolve_pending_payment(p.pk, "maybe")
        b.resolve_pending_payment(p.pk, "success", self.owner); inv.refresh_from_db(); p.refresh_from_db()
        self.assertEqual((p.status, inv.status, inv.outstanding, p.receipt_number is not None, p.transactions.count()), ("success", "paid", 0, True, 2))
        with self.assertRaises(b.BillingError): b.resolve_pending_payment(p.pk, "failed")                    # already resolved
        inv2 = self.open_invoice(D("500")); p2 = b.gateway_payment(inv2.pk, amount=D("500"), scenario="pending"); b.resolve_pending_payment(p2.pk, "failed"); inv2.refresh_from_db()
        self.assertEqual((inv2.outstanding, p2.receipt_number), (D("500.00"), None))
        p3 = b.gateway_payment(inv2.pk, amount=D("500"), scenario="pending")
        b.record_payment(inv2.pk, amount=D("500"), method="cash")                                           # settled another way meanwhile
        with self.assertRaises(b.BillingError): b.resolve_pending_payment(p3.pk, "success")

    def test_amount_rules_and_partial_multiple(self):
        inv = self.open_invoice(D("1000"))
        for amt in (0, -5, 1000.01):
            with self.assertRaises(b.BillingError): b.gateway_payment(inv.pk, amount=D(str(amt)), scenario="success")
        with self.assertRaises(b.BillingError): b.gateway_payment(inv.pk, amount=D("10"), scenario="explode")
        b.gateway_payment(inv.pk, amount=D("250"), scenario="success"); b.gateway_payment(inv.pk, amount=D("250"), scenario="success", token="t1")
        with self.assertRaises(b.BillingError): b.gateway_payment(inv.pk, amount=D("250"), scenario="success", token="t1")      # duplicate submit
        inv.refresh_from_db(); self.assertEqual(inv.outstanding, D("500.00"))
        b.gateway_payment(inv.pk, amount=D("500"), scenario="success"); inv.refresh_from_db(); self.assertEqual(inv.status, "paid")
        with self.assertRaises(b.BillingError): b.gateway_payment(inv.pk, amount=D("1"), scenario="success")                    # nothing left
        cancelled = self.bill(); b.cancel_invoice(cancelled.pk, "x")
        with self.assertRaises(b.BillingError): b.gateway_payment(cancelled.pk, amount=D("1"), scenario="success")

    def test_notifications_per_outcome(self):
        inv = self.open_invoice(D("900"))
        for sc, title, owner_title in (("success", "Payment successful", "Successful payment"), ("failed", "Payment failed", "Failed payment")):
            p = b.gateway_payment(inv.pk, amount=D("100"), scenario=sc); b.notify_payment(p); b.notify_payment(p)
            self.assertEqual(Notification.objects.filter(user=self.cuser, title=title).count(), 1, sc); self.assertEqual(Notification.objects.filter(user=self.owner, title=owner_title).count(), 1, sc)
        p = b.gateway_payment(inv.pk, amount=D("100"), scenario="pending"); b.notify_payment(p)
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Payment pending").exists()); self.assertTrue(Notification.objects.filter(user=self.owner, title="Pending payment").exists())

    def test_receipt_remaining_balance(self):
        inv = self.open_invoice(D("1000")); p1 = b.record_payment(inv.pk, amount=D("300"), method="cash"); p2 = b.record_payment(inv.pk, amount=D("200"), method="upi")
        self.assertEqual(b.receipt_context(p1)["remaining"], D("700.00")); self.assertEqual(b.receipt_context(p2)["remaining"], D("500.00"))
        self.assertTrue(p1.receipt_number and p2.receipt_number and p1.receipt_number != p2.receipt_number)


class BillingViewTests(BillBase):
    def test_service_bill_flow_via_views(self):
        job = self.paid_job(parts=[(self.filt, 1, "")]); self.login("sifan")
        self.assertContains(self.client.get(reverse("service:job_detail", args=[job.pk])), "Generate service bill")
        r = self.client.get(reverse("billing:service_invoice_new"), {"job": job.pk}); self.assertContains(r, "Billable items")
        key = f"svc:{self.svc_repair.pk}"
        self.assertContains(self.client.post(reverse("billing:service_invoice_new"), {"job": job.pk, f"price__{key}": "100"}), "reason is required")
        r = self.client.post(reverse("billing:service_invoice_new"), {"job": job.pk, f"price__{key}": "350", "extra_amount": "0"})
        inv = Invoice.objects.get(service_job=job); self.assertRedirects(r, reverse("billing:invoice_detail", args=[inv.pk]))
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Invoice generated").exists())
        self.assertContains(self.client.get(reverse("service:job_detail", args=[job.pk])), inv.invoice_number)
        self.assertRedirects(self.client.get(reverse("billing:service_invoice_new"), {"job": job.pk}), reverse("billing:invoice_detail", args=[inv.pk]))
        d = self.client.get(reverse("billing:invoice_detail", args=[inv.pk])); self.assertContains(d, "Credit notes"); self.assertContains(d, "Cancel invoice")
        self.client.post(reverse("billing:invoice_credit", args=[inv.pk]), {"amount": "50", "reason": "Goodwill"}); inv.refresh_from_db(); self.assertEqual(inv.adjustment_amount, D("50.00"))
        self.assertTrue(self.client.get(reverse("billing:invoice_pdf", args=[inv.pk])).content.startswith(b"%PDF"))

    def test_customer_pay_now_flow_and_receipt_access(self):
        inv = self.open_invoice(D("800")); self.login("cust1"); url = reverse("billing:pay_now", args=[inv.pk])
        r = self.client.get(url); self.assertContains(r, "MockGateway"); self.assertContains(r, "simulation only"); self.assertNotContains(r, "card number"); self.assertNotContains(r, 'name="card')
        r = self.client.post(url, {"amount": "300", "scenario": "success", "token": "k1"}); pay = Payment.objects.get()
        self.assertRedirects(r, reverse("billing:payment_result", args=[pay.pk])); self.assertContains(self.client.get(reverse("billing:payment_result", args=[pay.pk])), "Payment successful")
        self.client.post(url, {"amount": "300", "scenario": "success", "token": "k1"}); self.assertEqual(Payment.objects.count(), 1)           # double click ignored
        self.client.post(url, {"amount": "100", "scenario": "failed", "token": "k2"}); self.assertContains(self.client.get(reverse("billing:payment_result", args=[Payment.objects.first().pk])), "Payment failed")
        self.client.post(url, {"amount": "100", "scenario": "pending", "token": "k3"}); self.assertContains(self.client.get(url), "pending verification")
        self.assertContains(self.client.post(url, {"amount": "50", "scenario": "success", "token": "k4"}), "still pending")
        pdf = self.client.get(reverse("billing:receipt_pdf", args=[pay.pk])); self.assertEqual(pdf.status_code, 200); self.assertTrue(pdf.content.startswith(b"%PDF"))
        failed = Payment.objects.get(status="failed"); self.assertEqual(self.client.get(reverse("billing:receipt_pdf", args=[failed.pk])).status_code, 404)    # receipts only for successful payments
        self.assertContains(self.client.post(url, {"amount": "9999", "scenario": "success", "token": "k5"}), "still pending")
        self.client.logout(); self.login("cust2")
        for n, args in (("pay_now", [inv.pk]), ("payment_result", [pay.pk]), ("receipt_pdf", [pay.pk])):
            self.assertEqual(self.client.get(reverse(f"billing:{n}", args=args)).status_code, 404, n)                                            # other customer
        self.assertEqual(self.client.post(reverse("billing:pay_now", args=[inv.pk]), {"amount": "10", "scenario": "success"}).status_code, 404)
        self.client.logout(); self.assertEqual(self.client.get(url).status_code, 302)
        self.login("sifan"); self.assertEqual(self.client.get(reverse("billing:receipt_pdf", args=[pay.pk])).status_code, 200); self.assertEqual(self.client.get(url).status_code, 404)   # owner uses manual payments

    def test_owner_payment_pages_and_resolution(self):
        inv = self.open_invoice(D("500")); p = b.gateway_payment(inv.pk, amount=D("200"), scenario="pending", user=self.cuser); self.login("sifan")
        self.assertContains(self.client.get(reverse("billing:payment_list"), {"status": "pending", "method": "mock_gateway", "q": p.payment_number}), p.payment_number)
        self.assertEqual(self.client.get(reverse("billing:payment_list"), {"sort": "amount", "dir": "desc", "date_from": "2020-01-01"}).status_code, 200)
        self.assertContains(self.client.get(reverse("billing:payment_detail", args=[p.pk])), "Mark successful")
        self.client.post(reverse("billing:payment_resolve", args=[p.pk]), {"outcome": "success"}); p.refresh_from_db(); inv.refresh_from_db()
        self.assertEqual((p.status, inv.outstanding), ("success", D("300.00"))); self.assertTrue(Notification.objects.filter(user=self.cuser, title="Payment successful").exists())
        self.assertContains(self.client.get(reverse("billing:invoice_detail", args=[inv.pk])), p.payment_number)

    def test_rbac(self):
        inv = self.open_invoice(); p = b.record_payment(inv.pk, amount=D("10"), method="cash")
        for who in ("cust1", "tech1"):
            self.client.logout(); self.login(who)
            for n, a in (("payment_list", []), ("payment_detail", [p.pk]), ("invoice_detail", [inv.pk]), ("service_invoice_new", [])):
                self.assertEqual(self.client.get(reverse(f"billing:{n}", args=a)).status_code, 403, (who, n))
            for n in ("invoice_credit", "invoice_cancel", "invoice_payment"):
                self.assertEqual(self.client.post(reverse(f"billing:{n}", args=[inv.pk]), {"amount": "5", "reason": "x"}).status_code, 403, (who, n))
            self.assertEqual(self.client.post(reverse("billing:payment_resolve", args=[p.pk]), {"outcome": "success"}).status_code, 403)
        inv.refresh_from_db(); self.assertEqual(inv.adjustment_amount, 0)

    def test_sale_payment_uses_same_notification_path(self):
        from sales import services as sales
        s = sales.save_sale(customer=self.cust, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(1), "discount": D(0), "serials": []}], user=self.owner)
        sales.confirm_sale(s.pk, user=self.owner, payment_amount=D("100"), payment_method="cash")
        self.assertEqual(Notification.objects.filter(user=self.cuser, title="Payment successful").count(), 1); self.assertTrue(Notification.objects.filter(user=self.owner, title="Successful payment").exists())
