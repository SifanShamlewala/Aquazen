"""End-to-end business workflows (PDF §26) driven ONLY through the web screens, as each role would use them."""
from datetime import timedelta
from decimal import Decimal as D

from django.core import mail
from django.core.management import call_command
from django.urls import reverse

from audit.models import AuditLog
from billing.models import Invoice, Payment
from core.testing import PW, TODAY, AquaBase
from customers.models import Customer
from inventory import services as inv
from inventory.models import Purchase, StockTransaction
from machines.models import ROUnit
from maintenance.models import ComponentType, MaintenanceSchedule
from notifications.models import Notification
from service.models import ServiceJob, ServiceRequest


class E2E(AquaBase):
    def as_(self, who):
        self.client.logout()
        pw = getattr(self, "pw_for", {}).get(who, PW)
        r = self.client.post(reverse("accounts:login"), {"identifier": who, "password": pw})
        self.assertEqual(r.status_code, 302, (who, r.context and r.context.get("error")))

    def post(self, url_name, *args, expect=302, **data):
        r = self.client.post(reverse(url_name, args=args), data)
        self.assertEqual(r.status_code, expect, (url_name, r.status_code, getattr(r, "context", None) and r.context.get("errors")))
        return r

    def tech_complete(self, job, tech_login, *, part=None, qty="1", component=""):
        self.as_(tech_login); pk = job.pk
        self.post("service:my_job_action", pk, action="accept"); self.post("service:my_job_action", pk, action="start")
        self.post("service:my_job_work", pk, inspection_notes="Checked", diagnosis="Diagnosed", work_performed="Work done", service_notes="", completion_remarks="Finished", services=[self.svc_repair.pk])
        if part:
            self.post("service:my_job_part_add", pk, product=part.pk, quantity=qty, replaced_component=component)
        self.post("service:my_job_confirm", pk, mode="confirmed", name="Customer")
        self.post("service:my_job_submit", pk)
        job.refresh_from_db(); self.assertEqual(job.status, "submitted_for_review")

    def test_workflow_new_sale_installation_payment(self):          # §26.1 + §26.6 + §26.5
        ComponentType.objects.create(name="Sediment Filter", product=self.filt, standard_interval_days=180)
        # purchase & stock replenishment (§26.5)
        self.as_("sifan"); before = self.stock(self.ro)
        self.post("inventory:purchase_create", supplier=self.make_supplier().pk, purchase_date=TODAY.isoformat(), product=[self.ro.pk], quantity=["2"], unit_price=["7000"], discount=["0"], tax_rate=["18"])
        pur = Purchase.objects.get(); self.post("inventory:purchase_confirm", pur.pk); self.assertEqual(self.stock(self.ro), before + 2)
        self.post("inventory:purchase_payment", pur.pk, amount=str(pur.grand_total), method="cash", payment_date=TODAY.isoformat(), token="p1"); pur.refresh_from_db(); self.assertEqual(pur.payment_status, "paid")
        # customer registration + selection + sale
        self.post("customers:customer_create", name="Walk In", mobile="9877700001", email="walkin@example.com", address="5 Hill Rd", city="Blr", state="KA", pincode="560001",
                  create_login="on", password="walkin12345", confirm_password="walkin12345")
        cust = Customer.objects.get(mobile="9877700001"); self.assertIsNotNone(cust.user)
        self.post("sales:sale_create", customer=cust.pk, sale_date=TODAY.isoformat(), installation_charges="500", delivery_charges="0", include_installation="on",
                  product=[self.ro.pk], quantity=["1"], discount=["0"], unit_price=["1"], tax_rate=["0"], serials=["E2E-SN-1"])
        from sales.models import Sale
        sale = Sale.objects.get(); self.assertEqual(sale.grand_total, D("12390.00"))            # 10000 + 500 inst, 18% tax, prices from master
        self.post("sales:sale_confirm", sale.pk, payment_amount="2390", payment_method="upi", token="s1")
        sale.refresh_from_db(); invoice = sale.invoice; unit = ROUnit.objects.get(serial_number="E2E-SN-1")
        self.assertEqual((sale.status, invoice.paid_amount, invoice.outstanding, unit.status, self.stock(self.ro), unit.warranties.get().status), ("confirmed", D("2390.00"), D("10000.00"), "pending_installation", before + 1, "not_started"))
        req = ServiceRequest.objects.get(ro_unit=unit); self.assertEqual((req.request_type, req.status), ("installation", "approved"))
        # owner assigns technician
        self.post("service:job_create", service_request=req.pk, job_type="installation", technician=self.tech.pk, scheduled_date=TODAY.isoformat(), priority="normal")
        job = ServiceJob.objects.get(service_request=req)
        # technician installs
        self.as_("tech1"); pk = job.pk
        self.post("service:my_job_action", pk, action="accept"); self.post("service:my_job_action", pk, action="start")
        self.post("service:my_job_work", pk, work_performed="Installed and commissioned", completion_remarks="Customer trained", services=[self.svc_inst.pk]); self.post("service:my_job_confirm", pk, mode="confirmed", name="Walk In")
        self.post("service:my_job_submit", pk)
        # owner approves -> machine active, warranty starts, schedules exist
        self.as_("sifan"); self.post("service:job_review", pk, decision="approve")
        unit.refresh_from_db(); w = unit.warranties.get()
        self.assertEqual((unit.status, unit.installation_date, w.start_date, w.status), ("active", TODAY, TODAY, "active"))
        self.assertEqual(MaintenanceSchedule.objects.filter(ro_unit=unit, status="scheduled").count(), 1); self.assertEqual(unit.components.get().next_replacement_date, TODAY + timedelta(days=180))
        self.assertTrue(job.__class__.objects.get(pk=pk).report.report_number.startswith("SCR-"))
        # customer portal: sees everything, pays with MockGateway (§26.6)
        self.pw_for = {"walkin@example.com": "walkin12345"}
        self.as_("walkin@example.com"); r = self.client.get(reverse("core:customer_dashboard")); self.assertContains(r, unit.unit_id)
        self.assertContains(self.client.get(reverse("portal:unit_detail", args=[unit.pk])), "Sediment Filter")
        self.assertContains(self.client.get(reverse("portal:invoice_detail", args=[invoice.pk])), "Pay now")
        self.post("billing:pay_now", invoice.pk, amount="4000", scenario="failed", token="a1"); invoice.refresh_from_db(); self.assertEqual(invoice.outstanding, D("10000.00"))
        self.post("billing:pay_now", invoice.pk, amount="4000", scenario="pending", token="a2")
        self.post("billing:pay_now", invoice.pk, amount="100", scenario="success", token="a3", expect=200)          # blocked while a payment is pending
        pend = Payment.objects.get(status="pending")
        self.as_("sifan"); self.post("billing:payment_resolve", pend.pk, outcome="success"); invoice.refresh_from_db(); self.assertEqual((invoice.status, invoice.outstanding), ("partially_paid", D("6000.00")))
        self.as_("walkin@example.com"); self.post("billing:pay_now", invoice.pk, amount="6000", scenario="success", token="a4")
        invoice.refresh_from_db(); self.assertEqual((invoice.status, invoice.outstanding), ("paid", 0))
        last = Payment.objects.filter(status="success").latest("id"); self.assertTrue(self.client.get(reverse("billing:receipt_pdf", args=[last.pk])).content.startswith(b"%PDF"))
        # reports & ledgers agree
        self.as_("sifan"); res = self.client.get(reverse("reports:run", args=["payment_collection"]))
        self.assertContains(res, f"{sum(p.amount for p in Payment.objects.filter(status='success')):,.2f}")
        self.assertEqual(inv.check_integrity(), []); self.assertEqual(StockTransaction.objects.filter(txn_type="sale_outward").count(), 1)
        for action in ("customer_created", "sale_confirmed", "invoice_generated", "unit_activated", "job_completed", "payment_resolved", "purchase_confirmed"):
            self.assertTrue(AuditLog.objects.filter(action=action).exists(), action)
        cu = cust.user
        for t in ("RO purchase confirmed", "Invoice generated", "Installation scheduled", "Installation completed", "Payment successful", "Payment failed", "Payment pending"):
            self.assertTrue(Notification.objects.filter(user=cu, title=t).exists(), t)

    def make_supplier(self):
        from masters.models import Supplier
        return Supplier.objects.create(name="E2E Supplier")

    def test_workflow_repair_warranty_paid_filter_and_reminders(self):        # §26.2 + §26.4 + §26.3 + §26.7
        ComponentType.objects.create(name="Sediment Filter", product=self.filt, standard_interval_days=180)
        ComponentType.objects.create(name="RO Membrane", product=self.memb, standard_interval_days=540, warranty_months=6)
        unit = self.unit("E2E-W", installed=TODAY - timedelta(days=170))        # warranty active, sediment filter due in 10 days
        # --- customer books a repair; owner decides warranty coverage; job; technician; approval; zero bill
        self.as_("cust1")
        self.post("portal:book_service", ro_unit=unit.pk, request_type="repair", problem_category="leakage", problem_description="Leaking", priority="high")
        req = ServiceRequest.objects.get(); self.as_("sifan")
        self.post("service:request_coverage", req.pk, coverage="warranty", note="In warranty")
        self.post("service:job_create", service_request=req.pk, job_type="repair", technician=self.tech.pk, scheduled_date=TODAY.isoformat(), priority="high")
        job = ServiceJob.objects.get(); self.tech_complete(job, "tech1", part=self.memb, component="RO Membrane")
        self.as_("sifan"); self.post("service:job_review", job.pk, decision="approve")
        self.post("billing:service_invoice_new", job=job.pk); bill = Invoice.objects.get(service_job=job)
        self.assertEqual((bill.grand_total, bill.status, ServiceJob.objects.get(pk=job.pk).coverage), (D("0.00"), "paid", "warranty"))
        comp = unit.components.get(component_type__name="RO Membrane"); self.assertEqual((comp.last_replacement_date, comp.next_replacement_date), (TODAY, TODAY + timedelta(days=540)))
        self.assertEqual(unit.warranties.filter(warranty_type="component").count(), 1)                                   # component warranty from the replacement
        # --- reminders (§26.7): filter due in 10 days; run at due-7 -> customer notified once
        sched = MaintenanceSchedule.objects.get(ro_unit=unit, component_type__name="Sediment Filter", status="scheduled")
        MaintenanceSchedule.objects.filter(pk=sched.pk).update(due_date=TODAY + timedelta(days=7))
        self.post("maintenance:run_reminders"); self.post("maintenance:run_reminders")
        self.assertEqual(Notification.objects.filter(user=self.cuser, title="Upcoming filter replacement").count(), 1)
        # --- customer books filter replacement from the reminder; paid job; replaced; next schedule created
        self.as_("cust1"); self.post("portal:book_service", ro_unit=unit.pk, request_type="filter_replacement", problem_category="maintenance", problem_description="Reminder - filter change")
        req2 = ServiceRequest.objects.latest("id"); self.as_("sifan")
        self.post("service:job_create", service_request=req2.pk, job_type="filter_replacement", technician=self.tech2.pk, scheduled_date=TODAY.isoformat(), priority="normal")
        job2 = ServiceJob.objects.latest("id"); self.tech_complete(job2, "tech2", part=self.filt, component="Sediment Filter")
        self.as_("sifan")
        with self.captureOnCommitCallbacks(execute=True):
            self.post("service:job_review", job2.pk, decision="approve")
        sched.refresh_from_db(); new = MaintenanceSchedule.objects.get(ro_unit=unit, component_type__name="Sediment Filter", status="scheduled")
        self.assertEqual((sched.status, new.due_date), ("completed", TODAY + timedelta(days=180)))
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Next maintenance scheduled").exists())
        # --- paid bill -> customer pays; outstanding updates everywhere
        self.post("billing:service_invoice_new", job=job2.pk); bill2 = Invoice.objects.get(service_job=job2); self.assertGreater(bill2.grand_total, 0)
        self.as_("cust1"); self.post("billing:pay_now", bill2.pk, amount=str(bill2.grand_total), scenario="success", token="w1"); bill2.refresh_from_db(); self.assertEqual(bill2.status, "paid")
        h = self.client.get(reverse("portal:history")); self.assertContains(h, "Work done"); self.assertContains(h, "Sediment Filter")
        self.assertEqual(inv.check_integrity(), [])
        # duplicate reminders never appear on later runs
        call_command("run_reminders"); self.assertEqual(Notification.objects.filter(user=self.cuser, title="Upcoming filter replacement").count(), 1)
