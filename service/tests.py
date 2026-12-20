import shutil
from datetime import date, timedelta
from decimal import Decimal as D

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.services import create_user
from audit.models import AuditLog
from customers import services as cs
from inventory import services as inv
from inventory.models import StockReservation, StockTransaction
from machines import services as ms
from masters.models import Product, ProductCategory, ROBrand, ROModel, ServiceMaster, Unit
from notifications.models import Notification
from sales import services as sales
from service import services as svc
from service.models import ServiceCompletionReport, ServiceImage, ServiceJob, ServiceRequest

PW = "project123"
TODAY = date.today()
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def tearDownModule():
    shutil.rmtree(settings.PRIVATE_ROOT / "service", ignore_errors=True)


class Base(TestCase):
    def setUp(self):
        mk = lambda u, r, n, m: create_user(username=u, email=f"{u}@x.com", password=PW, role_code=r, full_name=n, mobile=m)
        self.owner, self.tech, self.tech2 = mk("sifan", "owner", "Sifan", "9000000001"), mk("tech1", "technician", "Ravi", "9000000002"), mk("tech2", "technician", "Anil", "9000000005")
        self.cuser, self.cuser2 = mk("cust1", "customer", "Cust One", "9000000003"), mk("cust2", "customer", "Cust Two", "9000000004")
        att = lambda u, n, m: cs.attach_registered_user(u, name=n, mobile=m, address="1 Road", city="Blr", state="KA", pincode="560001")
        self.cust, self.cust2 = att(self.cuser, "Cust One", "9000000003"), att(self.cuser2, "Cust Two", "9000000004")
        brand = ROBrand.objects.create(name="AquaPure")
        self.model = ROModel.objects.create(brand=brand, name="Pure 7L", model_number="AP7", ro_type="ro_uv", warranty_months=12)
        cat, unit = ProductCategory.objects.create(name="Cat"), Unit.objects.create(name="Piece")
        mkp = lambda n, c, t, price, **kw: Product.objects.create(name=n, code=c, category=cat, unit=unit, product_type=t, purchase_price=price / 2, selling_price=price, tax_rate=18, min_stock_level=1, **kw)
        self.ro = mkp("RO 7L", "PRD-RO", "complete_unit", 10000, ro_model=self.model)
        self.memb = mkp("Membrane", "PRD-M", "spare_part", 900)
        self.filt = mkp("Filter", "PRD-F", "filter", 200)
        inv.post_stock(self.memb.pk, txn_type="purchase_inward", qty_in=D("5"))
        inv.post_stock(self.filt.pk, txn_type="purchase_inward", qty_in=D("10"))
        inv.post_stock(self.ro.pk, txn_type="purchase_inward", qty_in=D("3"))
        self.svc_repair = ServiceMaster.objects.create(name="RO Repair", code="REP", standard_charge=350)
        self.svc_inst = ServiceMaster.objects.create(name="RO Installation", code="INST", standard_charge=500)
        self.unit = ms.register_unit(customer=self.cust, ro_model=self.model, serial_number="SN-1", installation_address="1 Road, Blr", purchase_date=TODAY, installation_date=TODAY,
                                     status="active", start_warranty_now=True)

    def stock(self, p):
        p.refresh_from_db(); return p.current_stock

    def request(self, rtype="repair", unit=None, **kw):
        return svc.create_request(customer=self.cust, ro_unit=unit or self.unit, request_type=rtype, description="Not purifying", user=self.owner, source="admin", **kw)

    def job(self, req=None, tech=None, jtype="repair", **kw):
        if req is None:
            req = self.request()
            svc.decide_coverage(req.pk, "paid", user=self.owner)
        return svc.create_job(job_type=jtype, customer=req.customer, ro_unit=req.ro_unit, technician=tech or self.tech, scheduled_date=TODAY, service_request=req, user=self.owner, **kw)

    def work(self, job, parts=(), tech=None):
        tech = tech or self.tech
        svc.technician_action(job.pk, tech, "accept"); svc.technician_action(job.pk, tech, "start")
        svc.save_work(job.pk, tech, inspection_notes="TDS high", diagnosis="Membrane choked", work_performed="Replaced membrane", service_notes="n", completion_remarks="All good", service_ids=[self.svc_repair.pk])
        for p, q in parts:
            svc.add_spare_part(job.pk, tech, p, q, "RO Membrane")
        svc.record_confirmation(job.pk, tech, mode="confirmed", name="Mrs Cust")

    def login(self, who):
        self.client.post(reverse("accounts:login"), {"identifier": who, "password": PW})


class RequestTests(Base):
    def test_create_and_validation(self):
        r = self.request(); self.assertRegex(r.request_number, r"^SR-\d{4}-0001$"); self.assertEqual((r.status, r.coverage), ("new", "pending"))
        self.assertEqual(self.request("general_service").coverage, "not_applicable")
        other = ms.register_unit(customer=self.cust2, ro_model=self.model, serial_number="SN-2", installation_address="x")
        with self.assertRaises(svc.ServiceError): self.request(unit=other)                               # not the customer's machine
        with self.assertRaises(svc.ServiceError): svc.create_request(customer=self.cust, ro_unit=self.unit, request_type="repair", description="  ")
        with self.assertRaises(svc.ServiceError): self.request(preferred_date=TODAY - timedelta(days=1))
        with self.assertRaises(svc.ServiceError): svc.create_request(customer=self.cust, ro_unit=self.unit, request_type="bogus", description="x")
        ms.change_status(self.unit.pk, "deactivated", reason="gone")
        with self.assertRaises(svc.ServiceError): self.request()

    def test_transitions_and_reasons(self):
        r = self.request()
        with self.assertRaises(svc.ServiceError): svc.set_request_status(r.pk, "completed")                # illegal jump
        with self.assertRaises(svc.ServiceError): svc.set_request_status(r.pk, "rejected")                 # reason needed
        with self.assertRaises(svc.ServiceError): svc.set_request_status(r.pk, "approved", user=self.owner)  # coverage pending on a repair
        svc.decide_coverage(r.pk, "paid"); svc.set_request_status(r.pk, "under_review"); svc.set_request_status(r.pk, "approved")
        self.assertEqual(list(r.history.values_list("to_status", flat=True)[:2]), ["approved", "under_review"])
        svc.set_request_status(r.pk, "cancelled", note="customer called")
        with self.assertRaises(svc.ServiceError): svc.set_request_status(r.pk, "approved")                 # terminal
        self.assertTrue(AuditLog.objects.filter(action="request_status").exists())

    def test_warranty_coverage_is_verified_not_assumed(self):
        r = self.request()
        svc.decide_coverage(r.pk, "warranty", note="Within terms"); r.refresh_from_db(); self.assertEqual(r.coverage, "warranty")
        w = self.unit.product_warranty; w.end_date = TODAY - timedelta(days=1); w.save()        # warranty expired
        r2 = self.request()
        with self.assertRaises(svc.ServiceError): svc.decide_coverage(r2.pk, "warranty")
        svc.decide_coverage(r2.pk, "paid")
        with self.assertRaises(svc.ServiceError): svc.decide_coverage(r2.pk, "free")
        no_w = ms.register_unit(customer=self.cust, ro_model=ROModel.objects.create(brand=self.model.brand, name="NoW", model_number="NW", ro_type="domestic_ro", warranty_months=0), serial_number="SN-NW", installation_address="x")
        with self.assertRaises(svc.ServiceError): svc.decide_coverage(self.request(unit=no_w).pk, "warranty")

    def test_notifications_on_create(self):
        r = self.request(); svc.notify_request_created(r)
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Service request received").exists())
        self.assertTrue(Notification.objects.filter(user=self.owner, title="New service request").exists())
        svc.notify_request_created(r); self.assertEqual(Notification.objects.filter(title="Service request received").count(), 1)   # deduped


class JobTests(Base):
    def test_create_job_flow(self):
        r = self.request()
        with self.assertRaises(svc.ServiceError): self.job(req=r)                                          # coverage undecided
        svc.decide_coverage(r.pk, "paid")
        j = self.job(req=r)
        r.refresh_from_db(); self.assertEqual((j.status, r.status, j.coverage), ("assigned", "assigned", "paid")); self.assertRegex(j.job_number, r"^JOB-\d{4}-0001$")
        self.assertEqual(j.assignments.count(), 1); self.assertEqual(j.history.get().to_status, "assigned")
        self.assertIn("approved", list(r.history.values_list("to_status", flat=True)))
        with self.assertRaises(svc.ServiceError): self.job(req=r, tech=create_user(username="t3", email="t3@x.com", password=PW, role_code="customer", full_name="x", mobile="9111111111"))   # not a technician
        self.tech2.is_active = False; self.tech2.save()
        with self.assertRaises(svc.ServiceError): self.job(req=r, tech=self.tech2)                          # inactive
        with self.assertRaises(svc.ServiceError): svc.create_job(job_type="repair", customer=self.cust, ro_unit=self.unit, technician=self.tech, scheduled_date=TODAY - timedelta(days=1))

    def test_standalone_preventive_job_without_request(self):
        j = svc.create_job(job_type="preventive_maintenance", customer=self.cust, ro_unit=self.unit, technician=self.tech, scheduled_date=TODAY, user=self.owner)
        self.assertIsNone(j.service_request); self.assertEqual(j.status, "assigned")

    def test_reassign_and_update(self):
        j = self.job(); self.work(j)
        j.refresh_from_db(); self.assertEqual(j.status, "in_progress")
        j2, old = svc.reassign_job(j.pk, self.tech2, user=self.owner, reason="Ravi unwell")
        j.refresh_from_db(); self.assertEqual((j.technician_id, j.status, old.pk), (self.tech2.pk, "assigned", self.tech.pk))
        self.assertEqual(j.assignments.filter(ended_at__isnull=True).count(), 1); self.assertEqual(j.assignments.count(), 2)
        with self.assertRaises(svc.ServiceError): svc.reassign_job(j.pk, self.tech2)
        svc.notify_job_assigned(j, reassigned_from=old)
        self.assertTrue(Notification.objects.filter(user=self.tech2, title="Job reassigned to you").exists()); self.assertTrue(Notification.objects.filter(user=self.tech, title="Job reassigned").exists())
        j, ch = svc.update_job(j.pk, scheduled_date=TODAY + timedelta(days=2), scheduled_time=None, priority="urgent", description="x", user=self.owner)
        self.assertEqual((ch, j.reschedule_count), ({"schedule": True, "priority": True}, 1)); svc.notify_job_changes(j, ch)
        self.assertTrue(Notification.objects.filter(user=self.tech2, title="Schedule change").exists()); self.assertTrue(Notification.objects.filter(user=self.tech2, title="Job priority changed").exists())
        with self.assertRaises(svc.ServiceError): svc.update_job(j.pk, scheduled_date=TODAY - timedelta(days=3), scheduled_time=None, priority="low", description="")

    def test_technician_isolation_and_transitions(self):
        j = self.job()
        with self.assertRaises(svc.ServiceError): svc.technician_action(j.pk, self.tech2, "accept")     # another technician's job
        with self.assertRaises(svc.ServiceError): svc.technician_action(j.pk, self.tech, "start")       # not accepted yet
        svc.technician_action(j.pk, self.tech, "accept"); svc.technician_action(j.pk, self.tech, "start")
        with self.assertRaises(svc.ServiceError): svc.technician_action(j.pk, self.tech, "hold")        # note required
        svc.technician_action(j.pk, self.tech, "hold", "Waiting for customer to return"); svc.technician_action(j.pk, self.tech, "resume")
        with self.assertRaises(svc.ServiceError): svc.technician_action(j.pk, self.tech, "accept")
        with self.assertRaises(svc.ServiceError): svc.save_work(j.pk, self.tech2, inspection_notes="", diagnosis="", work_performed="x", service_notes="", completion_remarks="", service_ids=[])
        h = list(j.history.values_list("to_status", flat=True)); self.assertEqual(h[:2], ["in_progress", "on_hold"])
        self.assertTrue(all(x.changed_by_id for x in j.history.all()))     # who/prev/new/when recorded
        j.refresh_from_db(); self.assertIsNotNone(j.started_at)

    def test_parts_rules(self):
        j = self.job(); svc.technician_action(j.pk, self.tech, "accept")
        with self.assertRaises(svc.ServiceError): svc.add_spare_part(j.pk, self.tech, self.memb, D("1"))   # not started
        svc.technician_action(j.pk, self.tech, "start")
        svc.add_spare_part(j.pk, self.tech, self.memb, D("2")); svc.add_spare_part(j.pk, self.tech, self.memb, D("1"))
        self.assertEqual(j.spare_parts.get().quantity, 3)                                                # merged, not duplicated
        with self.assertRaises(svc.ServiceError): svc.add_spare_part(j.pk, self.tech, self.memb, D("3")) # 6 > stock 5
        with self.assertRaises(svc.ServiceError): svc.add_spare_part(j.pk, self.tech, self.ro, D("1"))   # complete units are not spare parts
        with self.assertRaises(svc.ServiceError): svc.add_spare_part(j.pk, self.tech, self.filt, D("0"))
        svc.remove_spare_part(j.pk, self.tech, j.spare_parts.get().pk); self.assertEqual(j.spare_parts.count(), 0)
        self.assertEqual(self.stock(self.memb), 5)                                                         # selection never touches stock

    def test_confirmation_rules(self):
        j = self.job(); svc.technician_action(j.pk, self.tech, "accept"); svc.technician_action(j.pk, self.tech, "start")
        for kw in ({"mode": "confirmed", "name": ""}, {"mode": "not_available", "note": ""}, {"mode": "maybe"}):
            with self.assertRaises(svc.ServiceError): svc.record_confirmation(j.pk, self.tech, **kw)
        svc.record_confirmation(j.pk, self.tech, mode="not_available", note="Customer at office"); j.refresh_from_db(); self.assertEqual(j.confirmation_mode, "not_available")


class CompletionTests(Base):
    def test_submit_requires_complete_record(self):
        j = self.job(); svc.technician_action(j.pk, self.tech, "accept"); svc.technician_action(j.pk, self.tech, "start")
        with self.assertRaises(svc.ServiceError) as cm: svc.submit_for_review(j.pk, self.tech)
        for need in ("service performed", "work performed", "diagnosis", "completion remarks", "confirmation"): self.assertIn(need, str(cm.exception))
        j.refresh_from_db(); self.assertEqual(j.status, "in_progress")

    def test_reserve_on_submit_issue_once_on_approval(self):
        j = self.job(); self.work(j, [(self.memb, D("2")), (self.filt, D("3"))])
        svc.submit_for_review(j.pk, self.tech); j.refresh_from_db()
        self.assertEqual(j.status, "submitted_for_review"); self.assertEqual(StockReservation.objects.filter(status="reserved").count(), 2)
        self.assertEqual((self.stock(self.memb), inv.available_stock(self.memb)), (5, 3))                  # reserved, NOT issued
        self.assertEqual(StockTransaction.objects.filter(txn_type="repair_consumption").count(), 0)
        job, report = svc.complete_job(j.pk, user=self.owner)
        self.assertEqual((self.stock(self.memb), self.stock(self.filt)), (3, 7)); self.assertEqual(StockTransaction.objects.filter(txn_type="repair_consumption").count(), 2)
        self.assertEqual(set(j.spare_parts.values_list("status", flat=True)), {"issued"}); self.assertEqual(StockReservation.objects.filter(status="reserved").count(), 0)
        with self.assertRaises(svc.ServiceError): svc.complete_job(j.pk, user=self.owner)                   # no double deduction
        self.assertEqual(self.stock(self.memb), 3)
        j.refresh_from_db(); self.assertEqual(j.status, "completed"); self.assertIsNotNone(j.completed_at)
        self.assertEqual(j.service_request.status if False else ServiceRequest.objects.get(pk=j.service_request_id).status, "completed")
        d = report.data; self.assertEqual((d["job_number"], d["technician"].split(" (")[0], d["spare_parts"][0]["code"], d["services"]), (j.job_number, "Ravi", "PRD-M", ["RO Repair"]))
        self.assertIn("Confirmed by Mrs Cust", d["customer_confirmation"]); self.assertEqual(self.unit.last_service_date, TODAY)
        with self.assertRaises(PermissionError): report.save()
        with self.assertRaises(PermissionError): report.delete()
        self.assertEqual(inv.check_integrity(), [])

    def test_insufficient_stock_at_submit_is_atomic(self):
        j = self.job(); self.work(j, [(self.filt, D("4")), (self.memb, D("5"))])
        inv.reserve(self.memb, D("2"), reference_type="other", reference_id=1)                              # someone else reserved some
        with self.assertRaises(inv.StockError): svc.submit_for_review(j.pk, self.tech)
        j.refresh_from_db(); self.assertEqual(j.status, "in_progress"); self.assertEqual(set(j.spare_parts.values_list("status", flat=True)), {"selected"})
        self.assertEqual(StockReservation.objects.filter(status="reserved").count(), 1)                    # only the unrelated one

    def test_rework_releases_and_resubmit(self):
        j = self.job(); self.work(j, [(self.memb, D("1"))]); svc.submit_for_review(j.pk, self.tech)
        with self.assertRaises(svc.ServiceError): svc.reject_for_rework(j.pk, user=self.owner, note=" ")
        svc.reject_for_rework(j.pk, user=self.owner, note="Add after photo"); svc.notify_rework(ServiceJob.objects.get(pk=j.pk), "Add after photo")
        j.refresh_from_db(); self.assertEqual((j.status, j.review_note), ("rejected_for_rework", "Add after photo"))
        self.assertEqual((inv.reserved_qty(self.memb.pk), j.spare_parts.get().status), (0, "selected"))
        self.assertTrue(Notification.objects.filter(user=self.tech, title="Job returned for rework").exists())
        with self.assertRaises(svc.ServiceError): svc.save_work(j.pk, self.tech, inspection_notes="", diagnosis="d", work_performed="w", service_notes="", completion_remarks="c", service_ids=[self.svc_repair.pk])  # must restart first
        svc.technician_action(j.pk, self.tech, "start"); svc.submit_for_review(j.pk, self.tech); svc.complete_job(j.pk, user=self.owner)
        self.assertEqual(self.stock(self.memb), 4)

    def test_cancel_releases_and_reopens_request(self):
        j = self.job(); self.work(j, [(self.memb, D("1"))]); svc.submit_for_review(j.pk, self.tech)
        with self.assertRaises(svc.ServiceError): svc.cancel_job(j.pk, user=self.owner, reason=" ")
        svc.cancel_job(j.pk, user=self.owner, reason="Customer cancelled")
        r = ServiceRequest.objects.get(pk=j.service_request_id)
        self.assertEqual((r.status, inv.reserved_qty(self.memb.pk), self.stock(self.memb)), ("approved", 0, 5))
        j2 = svc.create_job(job_type="repair", customer=self.cust, ro_unit=self.unit, technician=self.tech2, scheduled_date=TODAY, service_request=r, user=self.owner)   # re-assign a fresh job
        r.refresh_from_db(); self.assertEqual((r.status, j2.status), ("assigned", "assigned"))

    def test_job_type_maps_to_consumption_txn(self):
        req = self.request("filter_replacement"); j = self.job(req=req, jtype="filter_replacement")
        svc.technician_action(j.pk, self.tech, "accept"); svc.technician_action(j.pk, self.tech, "start")
        svc.save_work(j.pk, self.tech, inspection_notes="", diagnosis="", work_performed="Changed filters", service_notes="", completion_remarks="Done", service_ids=[self.svc_repair.pk])
        svc.add_spare_part(j.pk, self.tech, self.filt, D("2")); svc.record_confirmation(j.pk, self.tech, mode="confirmed", name="X"); svc.submit_for_review(j.pk, self.tech); svc.complete_job(j.pk, user=self.owner)
        self.assertEqual(StockTransaction.objects.filter(txn_type="filter_consumption").count(), 1)

    def test_notifications_on_completion(self):
        j = self.job(); self.work(j); svc.notify_tech_action(ServiceJob.objects.get(pk=j.pk), "accept"); svc.submit_for_review(j.pk, self.tech); svc.notify_submitted(ServiceJob.objects.get(pk=j.pk))
        job, _ = svc.complete_job(j.pk, user=self.owner); svc.notify_completed(job)
        for u, t in ((self.owner, "Job accepted"), (self.owner, "Job submitted for review"), (self.cuser, "Service completed"), (self.tech, "Job approved")):
            self.assertTrue(Notification.objects.filter(user=u, title=t).exists(), t)


class WorkflowTests(Base):
    def test_sale_to_installation_to_active_warranty_then_warranty_repair(self):
        Product.objects.filter(pk=self.ro.pk).update(selling_price=D("10000"))
        s = sales.save_sale(customer=self.cust2, sale_date=TODAY, items=[{"product": self.ro, "quantity": D(1), "discount": D(0), "serials": ["SN-NEW"]}], include_installation=True, user=self.owner)
        _, invoice, units = sales.confirm_sale(s.pk, user=self.owner)
        u = units[0]; self.assertEqual((u.status, u.warranties.get().status), ("pending_installation", "not_started"))
        req = ServiceRequest.objects.get(ro_unit=u); self.assertEqual((req.request_type, req.status, req.source, req.coverage), ("installation", "approved", "system", "not_applicable"))
        self.assertEqual(req.customer_id, self.cust2.pk); self.assertFalse(Notification.objects.filter(title="Service request received", user=self.cuser2).exists())   # system request: no 'received' mail
        job = svc.create_job(job_type="installation", customer=self.cust2, ro_unit=u, technician=self.tech, scheduled_date=TODAY, service_request=req, user=self.owner)
        svc.notify_job_assigned(job); self.assertTrue(Notification.objects.filter(user=self.cuser2, title="Installation scheduled").exists())
        svc.technician_action(job.pk, self.tech, "accept"); svc.technician_action(job.pk, self.tech, "start")
        svc.save_work(job.pk, self.tech, inspection_notes="Site OK", diagnosis="", work_performed="Installed, flushed, TDS checked", service_notes="", completion_remarks="Demo given", service_ids=[self.svc_inst.pk])
        svc.record_confirmation(job.pk, self.tech, mode="confirmed", name="Cust Two"); svc.submit_for_review(job.pk, self.tech)
        j, rep = svc.complete_job(job.pk, user=self.owner); svc.notify_completed(j)
        u.refresh_from_db(); w = u.warranties.get()
        self.assertEqual((u.status, u.installation_date, u.installation_technician_id, w.start_date, w.status), ("active", TODAY, self.tech.pk, TODAY, "active"))
        self.assertTrue(Notification.objects.filter(user=self.cuser2, title="Installation completed").exists())
        self.assertEqual(ServiceRequest.objects.get(pk=req.pk).status, "completed")
        # §26.4 warranty repair on the same machine
        r2 = svc.create_request(customer=self.cust2, ro_unit=u, request_type="repair", description="No flow", user=self.cuser2, source="customer")
        svc.decide_coverage(r2.pk, "warranty", user=self.owner, note="Within 12 months")
        j2 = svc.create_job(job_type="repair", customer=self.cust2, ro_unit=u, technician=self.tech2, scheduled_date=TODAY, service_request=r2, user=self.owner)
        self.assertEqual(j2.coverage, "warranty")
        self.work(j2, [(self.memb, D("1"))], tech=self.tech2); svc.submit_for_review(j2.pk, self.tech2); svc.complete_job(j2.pk, user=self.owner)
        self.assertEqual(u.service_jobs.filter(status="completed").count(), 2); self.assertEqual(inv.check_integrity(), [])

    def test_rollback_if_installation_hook_fails(self):
        from sales.signals import sale_confirmed
        def boom(sender, **kw): raise RuntimeError("hook failed")
        sale_confirmed.connect(boom, weak=False, dispatch_uid="boom")
        try:
            s = sales.save_sale(customer=self.cust2, sale_date=TODAY, items=[{"product": self.ro, "quantity": D(1), "discount": D(0), "serials": ["SN-RB"]}], include_installation=True)
            with self.assertRaises(RuntimeError): sales.confirm_sale(s.pk)
        finally:
            sale_confirmed.disconnect(dispatch_uid="boom")
        s.refresh_from_db(); self.assertEqual((s.status, self.stock(self.ro)), ("draft", 3))


class ViewTests(Base):
    def req_post(self, **kw):
        d = {"customer": self.cust.pk, "ro_unit": self.unit.pk, "request_type": "repair", "problem_category": "leakage", "problem_description": "Leaking", "priority": "high"}
        d.update(kw)
        return self.client.post(reverse("service:request_create"), d)

    def test_pages_render_and_rbac(self):
        self.login("sifan"); j = self.job()
        for n, a in (("request_list", []), ("request_create", []), ("job_list", []), ("job_create", []), ("assignment", []), ("job_detail", [j.pk]), ("request_detail", [j.service_request_id])):
            self.assertEqual(self.client.get(reverse(f"service:{n}", args=a)).status_code, 200, n)
        self.assertContains(self.client.get(reverse("service:job_create"), {"request": j.service_request_id}), "Create &amp; assign")
        for who in ("cust1", "tech1"):
            self.client.logout(); self.login(who)
            for n, a in (("request_list", []), ("job_list", []), ("assignment", []), ("job_detail", [j.pk]), ("request_detail", [j.service_request_id])):
                self.assertEqual(self.client.get(reverse(f"service:{n}", args=a)).status_code, 403, (who, n))
            self.assertEqual(self.client.post(reverse("service:job_review", args=[j.pk]), {"decision": "approve"}).status_code, 403)
            self.assertEqual(self.client.post(reverse("service:job_assign", args=[j.pk]), {"technician": self.tech2.pk}).status_code, 403)
        self.client.logout(); self.assertEqual(self.client.get(reverse("service:my_jobs")).status_code, 302)
        self.login("cust1"); self.assertEqual(self.client.get(reverse("service:my_jobs")).status_code, 403)

    def test_owner_request_and_job_flow(self):
        self.login("sifan")
        img = SimpleUploadedFile("leak.png", PNG, content_type="image/png")
        r = self.req_post(images=img)
        req = ServiceRequest.objects.get(); self.assertRedirects(r, reverse("service:request_detail", args=[req.pk])); self.assertEqual(req.images.count(), 1)
        self.assertContains(self.client.post(reverse("service:request_create"), {"customer": self.cust.pk, "ro_unit": self.unit.pk, "request_type": "repair", "problem_description": ""}), "Describe the problem")
        bad = SimpleUploadedFile("x.png", b"not really", content_type="image/png"); self.assertContains(self.req_post(images=bad), "does not match")
        self.assertEqual(ServiceRequest.objects.count(), 1)
        self.client.post(reverse("service:request_action", args=[req.pk]), {"action": "approve"}); req.refresh_from_db(); self.assertEqual(req.status, "new")          # coverage not decided
        self.client.post(reverse("service:request_coverage", args=[req.pk]), {"coverage": "warranty", "note": "ok"}); req.refresh_from_db(); self.assertEqual(req.coverage, "warranty")
        r = self.client.post(reverse("service:job_create"), {"service_request": req.pk, "job_type": "repair", "technician": self.tech.pk, "scheduled_date": TODAY.isoformat(), "scheduled_time": "10:30", "priority": "high"})
        j = ServiceJob.objects.get(); self.assertRedirects(r, reverse("service:job_detail", args=[j.pk])); req.refresh_from_db()
        self.assertEqual((req.status, j.coverage, str(j.scheduled_time)), ("assigned", "warranty", "10:30:00"))
        self.assertTrue(Notification.objects.filter(user=self.tech, title="New job assignment").exists()); self.assertTrue(Notification.objects.filter(user=self.cuser, title="Technician assigned").exists())
        self.assertContains(self.client.get(reverse("service:job_list"), {"q": j.job_number, "status": "assigned", "tech": self.tech.pk, "type": "repair"}), j.job_number)
        self.client.post(reverse("service:job_assign", args=[j.pk]), {"technician": self.tech2.pk, "reason": "x"}); j.refresh_from_db(); self.assertEqual(j.technician_id, self.tech2.pk)
        self.client.post(reverse("service:job_edit", args=[j.pk]), {"scheduled_date": (TODAY + timedelta(days=1)).isoformat(), "scheduled_time": "", "priority": "urgent"}); j.refresh_from_db(); self.assertEqual((j.priority, j.reschedule_count), ("urgent", 1))
        self.client.post(reverse("service:job_cancel", args=[j.pk]), {"reason": ""}); j.refresh_from_db(); self.assertEqual(j.status, "assigned")
        self.client.post(reverse("service:job_cancel", args=[j.pk]), {"reason": "No longer needed"}); j.refresh_from_db(); self.assertEqual(j.status, "cancelled")

    def test_technician_portal_end_to_end(self):
        j = self.job(); self.login("tech1")
        self.assertContains(self.client.get(reverse("service:my_jobs")), j.job_number)
        self.assertContains(self.client.get(reverse("service:my_job_detail", args=[j.pk])), "Accept job")
        pk = j.pk
        self.client.post(reverse("service:my_job_action", args=[pk]), {"action": "accept"}); self.client.post(reverse("service:my_job_action", args=[pk]), {"action": "start"})
        self.client.post(reverse("service:my_job_work", args=[pk]), {"inspection_notes": "i", "diagnosis": "d", "work_performed": "w", "service_notes": "n", "completion_remarks": "c", "services": [self.svc_repair.pk]})
        self.client.post(reverse("service:my_job_part_add", args=[pk]), {"product": self.memb.pk, "quantity": "9"})              # > stock: rejected
        self.assertEqual(j.spare_parts.count(), 0)
        self.client.post(reverse("service:my_job_part_add", args=[pk]), {"product": self.memb.pk, "quantity": "1", "replaced_component": "Membrane"})
        self.client.post(reverse("service:my_job_photo", args=[pk]), {"kind": "before", "photos": SimpleUploadedFile("b.png", PNG, content_type="image/png")})
        self.client.post(reverse("service:my_job_photo", args=[pk]), {"kind": "after", "photos": SimpleUploadedFile("a.exe", b"MZ", content_type="application/octet-stream")})
        self.assertEqual(j.images.count(), 1)
        self.client.post(reverse("service:my_job_submit", args=[pk])); j.refresh_from_db(); self.assertEqual(j.status, "in_progress")   # confirmation missing
        self.client.post(reverse("service:my_job_confirm", args=[pk]), {"mode": "confirmed", "name": "Cust One"})
        self.client.post(reverse("service:my_job_submit", args=[pk])); j.refresh_from_db(); self.assertEqual(j.status, "submitted_for_review")
        self.assertTrue(Notification.objects.filter(user=self.owner, title="Job submitted for review").exists())
        self.client.logout(); self.login("sifan")
        self.assertContains(self.client.get(reverse("service:job_detail", args=[pk])), "Approve &amp; complete")
        self.client.post(reverse("service:job_review", args=[pk]), {"decision": "approve"}); j.refresh_from_db(); self.assertEqual(j.status, "completed")
        rep = j.report; self.assertEqual(self.stock(self.memb), 4)
        self.client.logout(); self.login("tech1")
        self.assertContains(self.client.get(reverse("service:my_job_history")), j.job_number); self.assertContains(self.client.get(reverse("service:my_reports")), rep.report_number)
        self.assertContains(self.client.get(reverse("service:report_detail", args=[rep.pk])), "SERVICE COMPLETION REPORT")
        pdf = self.client.get(reverse("service:report_pdf", args=[rep.pk])); self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertContains(self.client.get(reverse("core:technician_dashboard")), "Completed Jobs")

    def test_other_technician_cannot_touch_job(self):
        j = self.job(); self.login("tech2")
        self.assertEqual(self.client.get(reverse("service:my_job_detail", args=[j.pk])).status_code, 404)
        for n in ("my_job_action", "my_job_work", "my_job_part_add", "my_job_photo", "my_job_confirm", "my_job_submit"):
            self.assertEqual(self.client.post(reverse(f"service:{n}", args=[j.pk]), {"action": "accept"}).status_code, 404, n)
        j.refresh_from_db(); self.assertEqual(j.status, "assigned")
        self.assertNotContains(self.client.get(reverse("service:my_jobs")), j.job_number)

    def test_photo_and_report_access_control(self):
        self.login("sifan")
        self.req_post(images=SimpleUploadedFile("leak.png", PNG, content_type="image/png"))
        req = ServiceRequest.objects.get(); svc.decide_coverage(req.pk, "paid"); j = self.job(req=req)
        img = req.images.get(); url = reverse("service:photo", args=[img.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.logout(); self.assertEqual(self.client.get(url).status_code, 302)
        for who, code in (("cust1", 200), ("cust2", 404), ("tech1", 200), ("tech2", 404)):
            self.client.logout(); self.login(who); self.assertEqual(self.client.get(url).status_code, code, who)
        self.assertNotIn("/private_media/", self.client.get(url).headers.get("Location", ""))
        self.assertFalse(str(settings.PRIVATE_ROOT).startswith(str(settings.MEDIA_ROOT)))
        self.work(j, [(self.memb, D("1"))]); svc.submit_for_review(j.pk, self.tech); _, rep = svc.complete_job(j.pk, user=self.owner)
        for who, code in (("cust1", 200), ("cust2", 404), ("tech2", 404), ("tech1", 200)):
            self.client.logout(); self.login(who); self.assertEqual(self.client.get(reverse("service:report_detail", args=[rep.pk])).status_code, code, who)
            self.assertEqual(self.client.get(reverse("service:report_pdf", args=[rep.pk])).status_code, code, who)

    def test_dashboards_show_real_service_numbers(self):
        j = self.job(); self.login("sifan"); r = self.client.get(reverse("core:admin_dashboard"))
        self.assertContains(r, "Total Service Requests"); self.assertContains(r, j.service_request.request_number)
        self.client.logout(); self.login("tech1"); r = self.client.get(reverse("core:technician_dashboard")); self.assertContains(r, "Today&#x27;s Jobs"); self.assertContains(r, j.job_number)

    def test_customer_detail_and_unit_detail_show_service_data(self):
        j = self.job(); self.login("sifan")
        self.assertContains(self.client.get(reverse("customers:customer_detail", args=[self.cust.pk])), j.service_request.request_number)
        self.assertContains(self.client.get(reverse("machines:unit_detail", args=[self.unit.pk])), j.job_number)
