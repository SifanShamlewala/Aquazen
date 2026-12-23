from datetime import timedelta
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from billing import services as b
from core.testing import PW, TODAY, AquaBase
from machines import services as ms
from machines.models import ROUnit
from maintenance.models import ComponentType
from notifications.models import Notification
from sales import services as sales
from service import services as svc
from service.models import ServiceRequest

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class PortalBase(AquaBase):
    def setUp(self):
        super().setUp()
        ComponentType.objects.create(name="Sediment Filter", product=self.filt, standard_interval_days=180)
        self.u1 = self.unit("SN-C1"); self.u2 = self.unit("SN-C2", cust=self.cust2)


class IsolationTests(PortalBase):
    def test_roles_and_anonymous(self):
        urls = [reverse(f"portal:{n}") for n in ("units", "maintenance", "warranties", "book_service", "requests", "history", "purchases", "invoices", "payments", "unit_register")]
        for u in urls:
            self.client.logout(); self.assertEqual(self.client.get(u).status_code, 302, u)
        for who in ("sifan", "tech1"):
            self.client.logout(); self.login(who)
            for u in urls:
                self.assertEqual(self.client.get(u).status_code, 403, (who, u))
        self.client.logout(); self.login("cust1")
        for u in urls:
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertEqual(self.client.get(reverse("core:customer_dashboard")).status_code, 200)

    def test_customer_cannot_see_or_touch_other_customers_data(self):
        req2 = svc.create_request(customer=self.cust2, ro_unit=self.u2, request_type="repair", description="theirs", user=self.cuser2)
        sale2 = sales.save_sale(customer=self.cust2, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(1), "discount": D(0), "serials": []}]); _, inv2, _ = sales.confirm_sale(sale2.pk)
        pay2 = b.record_payment(inv2.pk, amount=D("10"), method="cash")
        self.login("cust1")
        for name, arg in (("unit_detail", self.u2.pk), ("request_detail", req2.pk), ("invoice_detail", inv2.pk)):
            self.assertEqual(self.client.get(reverse(f"portal:{name}", args=[arg])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("portal:request_cancel", args=[req2.pk])).status_code, 404)
        req2.refresh_from_db(); self.assertEqual(req2.status, "new")
        for name in ("units", "requests", "invoices", "payments", "purchases", "maintenance", "warranties"):
            page = self.client.get(reverse(f"portal:{name}")).content.decode()
            for secret in (self.u2.unit_id, req2.request_number, inv2.invoice_number, pay2.payment_number, sale2.sale_number):
                self.assertNotIn(secret, page, (name, secret))
        for n, a in (("pay_now", [inv2.pk]), ("invoice_pdf", [inv2.pk]), ("invoice_print", [inv2.pk]), ("payment_result", [pay2.pk])):
            self.assertEqual(self.client.get(reverse(f"billing:{n}", args=a)).status_code, 404, n)
        self.assertEqual(self.client.get(reverse("service:photo", args=[1])).status_code, 404)
        page = self.client.get(reverse("portal:units"), {"q": "SN-C2"}).content.decode()
        self.assertNotIn(self.u2.unit_id, page); self.assertIn("No machines registered", page)                      # search cannot reach other customers' rows

    def test_dashboard_numbers(self):
        svc.create_request(customer=self.cust, ro_unit=self.u1, request_type="inspection", description="x", user=self.cuser)
        s = sales.save_sale(customer=self.cust, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(2), "discount": D(0), "serials": []}]); _, inv, _ = sales.confirm_sale(s.pk, payment_amount=D("100"), payment_method="cash")
        self.completed_job(self.u1, "filter_replacement", parts=[(self.filt, 1, "")])
        self.login("cust1"); r = self.client.get(reverse("core:customer_dashboard")); stats = dict((l, v) for l, v, *_ in r.context["stats"])
        self.assertEqual((stats["Registered RO Units"], stats["Active Machines"], stats["Active Warranties"], stats["Pending Service Requests"], stats["Completed Services"]), (1, 1, 1, 1, 1))
        self.assertEqual(stats["Outstanding Bills"], f"₹{D(inv.outstanding) + sum((i.outstanding for i in __import__('billing.models', fromlist=['Invoice']).Invoice.objects.filter(customer=self.cust, status__in=['issued','partially_paid','overdue']).exclude(pk=inv.pk)), D(0)):,.2f}")
        for section in ("My RO units", "Upcoming filter replacement", "Warranty alerts", "Recent service requests", "Recent service history", "Recent purchases", "Pending invoices", "Recent payments", "Notifications"):
            self.assertContains(r, section)


class BookingTests(PortalBase):
    def book(self, **kw):
        d = {"ro_unit": self.u1.pk, "request_type": "repair", "problem_category": "leakage", "problem_description": "Leaking at the tap", "priority": "high"}
        d.update(kw)
        return self.client.post(reverse("portal:book_service"), d)

    def test_book_track_cancel(self):
        self.login("cust1")
        r = self.book(images=SimpleUploadedFile("leak.png", PNG, content_type="image/png"))
        req = ServiceRequest.objects.get(); self.assertRedirects(r, reverse("portal:request_detail", args=[req.pk]))
        self.assertEqual((req.customer_id, req.source, req.status, req.images.count()), (self.cust.pk, "customer", "new", 1)); self.assertRegex(req.request_number, r"^SR-\d{4}-\d{4}$")
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Service request received").exists()); self.assertTrue(Notification.objects.filter(user=self.owner, title="New service request").exists())
        d = self.client.get(reverse("portal:request_detail", args=[req.pk])); self.assertContains(d, "A technician will be assigned"); self.assertContains(d, "Cancel request")
        self.assertContains(self.client.get(reverse("portal:requests"), {"q": req.request_number, "status": "new"}), req.request_number)
        self.client.post(reverse("portal:request_cancel", args=[req.pk])); req.refresh_from_db(); self.assertEqual(req.status, "cancelled")

    def test_validation_and_ownership(self):
        self.login("cust1")
        self.assertContains(self.book(ro_unit=self.u2.pk), "Select one of your registered machines")        # another customer's machine
        self.assertContains(self.book(problem_description=" "), "Describe the problem")
        self.assertContains(self.book(preferred_date="2020-01-01"), "cannot be in the past")
        self.assertContains(self.book(images=SimpleUploadedFile("x.png", b"fake", content_type="image/png")), "does not match")
        self.assertContains(self.book(priority="critical"), "valid priority")
        self.assertEqual(ServiceRequest.objects.count(), 0)

    def test_customer_sees_technician_only_after_assignment_and_cannot_cancel_then(self):
        self.login("cust1"); self.book(); req = ServiceRequest.objects.get()
        self.assertNotContains(self.client.get(reverse("portal:request_detail", args=[req.pk])), "Ravi")
        svc.decide_coverage(req.pk, "paid"); job = svc.create_job(job_type="repair", customer=self.cust, ro_unit=self.u1, technician=self.tech, scheduled_date=TODAY + timedelta(days=1), service_request=req, user=self.owner)
        d = self.client.get(reverse("portal:request_detail", args=[req.pk])); self.assertContains(d, "Ravi"); self.assertContains(d, "9000000002"); self.assertNotContains(d, "Cancel request")
        self.client.post(reverse("portal:request_cancel", args=[req.pk])); req.refresh_from_db(); self.assertEqual(req.status, "assigned")

    def test_history_shows_parts_charges_and_report(self):
        job = self.completed_job(self.u1, "repair", parts=[(self.memb, 1, "")], services=self.svc_repair); inv = b.create_service_invoice(job.pk); b.notify_invoice_generated(inv)
        self.login("cust1"); r = self.client.get(reverse("portal:history"))
        self.assertContains(r, "Membrane"); self.assertContains(r, "Ravi"); self.assertContains(r, f"{inv.grand_total:,.2f}"); self.assertContains(r, "Report")
        rep = job.report; self.assertEqual(self.client.get(reverse("service:report_detail", args=[rep.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse("portal:invoice_detail", args=[inv.pk])), "Pay now")
        self.assertContains(self.client.get(reverse("portal:invoices"), {"status": "issued", "type": "service"}), inv.invoice_number)
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Invoice generated").exists())

    def test_invoice_payment_receipt_loop(self):
        s = sales.save_sale(customer=self.cust, sale_date=TODAY, items=[{"product": self.filt, "quantity": D(1), "discount": D(0), "serials": []}]); _, inv, _ = sales.confirm_sale(s.pk)
        self.login("cust1"); self.assertContains(self.client.get(reverse("portal:invoices")), "Pay now")
        self.client.post(reverse("billing:pay_now", args=[inv.pk]), {"amount": str(inv.grand_total), "scenario": "success", "token": "z"}); inv.refresh_from_db(); self.assertEqual(inv.status, "paid")
        self.assertContains(self.client.get(reverse("portal:payments")), "Receipt"); self.assertNotContains(self.client.get(reverse("portal:invoices")), "Pay now")
        self.assertContains(self.client.get(reverse("portal:purchases")), s.sale_number)


class MachineRegistrationTests(PortalBase):
    def reg(self, **kw):
        d = {"ro_model": self.model.pk, "serial_number": "mine-1", "purchase_date": (TODAY - timedelta(days=100)).isoformat(), "installation_date": (TODAY - timedelta(days=90)).isoformat()}
        d.update(kw)
        return self.client.post(reverse("portal:unit_register"), d)

    def test_request_verification_and_approval(self):
        self.login("cust1"); r = self.reg(); u = ROUnit.objects.get(serial_number="MINE-1")
        self.assertRedirects(r, reverse("portal:unit_detail", args=[u.pk])); self.assertEqual((u.verification_status, u.status, u.source, u.customer_id), ("pending", "pending_installation", "customer", self.cust.pk))
        self.assertEqual(u.components.count(), 0); self.assertTrue(Notification.objects.filter(user=self.owner, title="RO unit registration request").exists())
        self.assertContains(self.client.get(reverse("portal:unit_detail", args=[u.pk])), "waiting for verification")
        self.assertContains(self.client.post(reverse("portal:book_service"), {"ro_unit": u.pk, "request_type": "repair", "problem_description": "x"}), "Select one of your registered machines")   # cannot book yet
        self.client.logout(); self.login("sifan")
        self.client.post(reverse("machines:unit_verify", args=[u.pk]), {"decision": "approve"}); u.refresh_from_db()
        self.assertEqual((u.verification_status, u.status), ("verified", "active")); self.assertEqual(u.components.count(), 1)                        # activated -> components tracked
        w = u.product_warranty; self.assertEqual((w.start_date, w.status), (TODAY - timedelta(days=90), "active"))
        self.client.logout(); self.login("cust1"); self.assertContains(self.client.get(reverse("portal:book_service")), "mine-1".upper())

    def test_rejection_and_duplicate_serial(self):
        self.login("cust1"); self.reg(); u = ROUnit.objects.get(serial_number="MINE-1")
        self.assertContains(self.reg(), "already registered")
        self.client.logout(); self.login("sifan"); self.client.post(reverse("machines:unit_verify", args=[u.pk]), {"decision": "reject"}); u.refresh_from_db()
        self.assertEqual((u.verification_status, u.status), ("rejected", "deactivated"))
        self.client.logout(); self.login("cust1"); self.assertContains(self.client.get(reverse("portal:unit_detail", args=[u.pk])), "could not be verified")

    def test_validation(self):
        self.login("cust1")
        for kw, msg in (({"ro_model": ""}, "Select your purifier model"), ({"serial_number": " "}, "Enter the serial number"), ({"purchase_date": "2999-01-01"}, "future"),
                        ({"installation_date": (TODAY - timedelta(days=200)).isoformat()}, "before the purchase date")):
            self.assertContains(self.reg(**kw), msg)
        self.assertEqual(ROUnit.objects.filter(source="customer").count(), 0)
