from datetime import timedelta
from decimal import Decimal as D

from django.core import mail
from django.core.management import call_command
from django.urls import reverse

from core.testing import TODAY, AquaBase
from machines import services as ms
from masters.models import Product
from maintenance import services as m
from maintenance.models import ComponentReplacementHistory, ComponentType, MaintenanceReminder, MaintenanceSchedule, ModelComponentInterval, ROUnitComponent, WarrantyReminder
from notifications.models import Notification
from sales import services as sales
from service import services as svc


class MaintBase(AquaBase):
    def setUp(self):
        super().setUp()
        self.ct_filter = ComponentType.objects.create(name="Sediment Filter", product=self.filt, standard_interval_days=180)
        self.ct_memb = ComponentType.objects.create(name="RO Membrane", product=self.memb, standard_interval_days=540, warranty_months=6)
        self.ct_uv = ComponentType.objects.create(name="UV Lamp", product=self.uv, standard_interval_days=365)
        self.ct_uv.applicable_models.set([self.model])          # UV only on the UV model


class ComponentTests(MaintBase):
    def test_interval_resolution_order(self):
        u = self.unit()
        self.assertEqual(m.resolve_interval(u, self.ct_filter), 180)                                   # component standard
        ModelComponentInterval.objects.create(ro_model=self.model, component_type=self.ct_filter, interval_days=120)
        self.assertEqual(m.resolve_interval(u, self.ct_filter), 120)                                   # model specific
        self.assertEqual(m.resolve_interval(u, self.ct_filter, override=90), 90)                       # machine override wins
        self.assertEqual(m.resolve_interval(self.unit("SN-2", model=self.model2), self.ct_filter), 180)   # other model unaffected

    def test_components_registered_automatically_when_machine_becomes_active(self):
        u = self.unit(installed=TODAY - timedelta(days=10))
        comps = {c.component_type.name: c for c in u.components.all()}
        self.assertEqual(set(comps), {"Sediment Filter", "RO Membrane", "UV Lamp"})
        self.assertEqual(comps["Sediment Filter"].next_replacement_date, TODAY - timedelta(days=10) + timedelta(days=180))
        s = u.maintenance_schedules.get(component_type=self.ct_filter); self.assertEqual((s.status, s.source, s.due_date), ("scheduled", "installation", comps["Sediment Filter"].next_replacement_date))
        self.assertRegex(s.maintenance_number, r"^MNT-\d{4}-\d{4}$")
        non_uv = self.unit("SN-2", model=self.model2); self.assertNotIn("UV Lamp", [c.component_type.name for c in non_uv.components.all()])   # applicability respected
        self.ct_memb.is_active = False; self.ct_memb.save()
        self.assertNotIn("RO Membrane", [c.component_type.name for c in self.unit("SN-3").components.all()])                                         # inactive skipped

    def test_pending_unit_gets_components_only_after_installation(self):
        u = self.unit("SN-P", status="pending_installation", installation_date=None, start_warranty_now=False)
        self.assertEqual(u.components.count(), 0)
        ms.activate_unit(u.pk, installation_date=TODAY); ms.activate_unit(u.pk, installation_date=TODAY)
        self.assertEqual(u.components.count(), 3); self.assertEqual(u.maintenance_schedules.count(), 3)    # idempotent

    def test_manual_add_and_duplicates(self):
        u = self.unit("SN-M", model=self.model2)
        with self.assertRaises(m.MaintenanceError): m.install_component(u, self.ct_filter, installation_date=TODAY)       # already tracked
        c, s = m.install_component(u, self.ct_uv, installation_date=TODAY, source="manual"); self.assertEqual(s.source, "manual")

    def test_override_interval_recalculates(self):
        u = self.unit(); c = u.components.get(component_type=self.ct_filter)
        m.override_interval(c.pk, 90); c.refresh_from_db()
        self.assertEqual((c.interval_days, c.next_replacement_date), (90, TODAY + timedelta(days=90)))
        self.assertEqual(c.schedules.get(status="scheduled").due_date, c.next_replacement_date)
        m.override_interval(c.pk, None); c.refresh_from_db(); self.assertEqual(c.interval_days, 180)
        with self.assertRaises(m.MaintenanceError): m.override_interval(c.pk, -5)

    def test_reschedule_and_cancel_need_reasons(self):
        u = self.unit(); s = u.maintenance_schedules.first()
        with self.assertRaises(m.MaintenanceError): m.reschedule(s.pk, TODAY + timedelta(days=5), " ")
        MaintenanceReminder.objects.create(schedule=s, stage="d30")
        m.reschedule(s.pk, TODAY + timedelta(days=5), "Customer travelling"); s.refresh_from_db()
        self.assertEqual((s.due_date, s.reminders.count()), (TODAY + timedelta(days=5), 0)); self.assertEqual(s.unit_component.next_replacement_date, s.due_date)
        with self.assertRaises(m.MaintenanceError): m.cancel_schedule(s.pk, "")
        m.cancel_schedule(s.pk, "Machine sold"); 
        with self.assertRaises(m.MaintenanceError): m.cancel_schedule(s.pk, "again")

    def test_buckets_and_counts(self):
        u = self.unit(); MaintenanceSchedule.objects.all().delete()
        comps = list(u.components.all())
        for c, d in zip(comps, (-3, 0, 5)):
            c.schedules.all().delete(); m._new_schedule(c, TODAY + timedelta(days=d), "manual")
        counts = m.bucket_counts()
        self.assertEqual((counts["overdue"], counts["today"], counts["7"], counts["future"]), (1, 1, 1, 0))
        qs = MaintenanceSchedule.objects.all()
        self.assertEqual(m.bucket_filter(qs, "overdue").count(), 1); self.assertEqual(m.bucket_filter(qs, "30").count(), 0)


class ReplacementWorkflowTests(MaintBase):
    def test_filter_replacement_updates_everything(self):          # PDF §26.3
        u = self.unit(installed=TODAY - timedelta(days=170))
        old = u.maintenance_schedules.get(component_type=self.ct_filter)
        with self.captureOnCommitCallbacks(execute=True):
            job = self.completed_job(u, "filter_replacement", parts=[(self.filt, 1, "")])
        c = u.components.get(component_type=self.ct_filter); c.refresh_from_db()
        self.assertEqual((c.last_replacement_date, c.next_replacement_date, c.last_technician_id), (TODAY, TODAY + timedelta(days=180), self.tech.pk))
        h = ComponentReplacementHistory.objects.get(); self.assertEqual((h.service_job_id, h.previous_replacement_date, h.product_id, h.stock_txn_id is not None), (job.pk, TODAY - timedelta(days=170), self.filt.pk, True))
        old.refresh_from_db(); self.assertEqual((old.status, old.completed_job_id), ("completed", job.pk))
        new = c.schedules.get(status="scheduled"); self.assertEqual((new.due_date, new.source), (TODAY + timedelta(days=180), "replacement"))
        self.assertEqual(c.schedules.count(), 2)                                                          # old kept, never deleted
        self.assertEqual(self.stock(self.filt), 9)
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Next maintenance scheduled").exists())
        self.assertEqual(u.components.get(component_type=self.ct_memb).history.count(), 0)                 # untouched components unchanged

    def test_membrane_replacement_creates_component_warranty_and_matches_by_name(self):
        u = self.unit()
        job = self.completed_job(u, "repair", parts=[(self.memb, 1, "ro membrane")], services=self.svc_repair)
        self.assertEqual(ComponentReplacementHistory.objects.filter(component_type=self.ct_memb).count(), 1)
        w = u.warranties.get(warranty_type="component"); self.assertEqual((w.start_date, w.status, w.product_id), (TODAY, "active", self.memb.pk))
        self.assertEqual(u.components.get(component_type=self.ct_memb).warranty_end_date, w.end_date)

    def test_unmatched_part_and_installation_do_not_touch_components(self):
        other = Product.objects.create(name="Connector", code="PRD-C", category=self.filt.category, unit=self.filt.unit, product_type="spare_part", selling_price=10, current_stock=5)
        u = self.unit(); before = ComponentReplacementHistory.objects.count()
        self.completed_job(u, "repair", parts=[(other, 1, "Elbow connector")], services=self.svc_repair)
        self.assertEqual(ComponentReplacementHistory.objects.count(), before)

    def test_replacement_is_idempotent_per_job(self):
        u = self.unit(); job = self.completed_job(u, "filter_replacement", parts=[(self.filt, 1, "")])
        n = ComponentReplacementHistory.objects.count()
        m.record_replacement(u, self.ct_filter, product=self.filt, job=job); self.assertEqual(ComponentReplacementHistory.objects.count(), n)

    def test_full_chain_sale_install_schedule(self):
        s = sales.save_sale(customer=self.cust2, sale_date=TODAY, items=[{"product": self.ro, "quantity": D(1), "discount": D(0), "serials": ["SN-NEW"]}], include_installation=True, user=self.owner)
        _, _, units = sales.confirm_sale(s.pk, user=self.owner); u = units[0]
        self.assertEqual(u.components.count(), 0)                                                          # nothing until installed
        req = u.service_requests.get(); job = svc.create_job(job_type="installation", customer=self.cust2, ro_unit=u, technician=self.tech, scheduled_date=TODAY, service_request=req, user=self.owner)
        svc.technician_action(job.pk, self.tech, "accept"); svc.technician_action(job.pk, self.tech, "start")
        svc.save_work(job.pk, self.tech, inspection_notes="", diagnosis="", work_performed="Installed", service_notes="", completion_remarks="ok", service_ids=[self.svc_inst.pk])
        svc.record_confirmation(job.pk, self.tech, mode="confirmed", name="X"); svc.submit_for_review(job.pk, self.tech); svc.complete_job(job.pk, user=self.owner)
        u.refresh_from_db()
        self.assertEqual((u.status, u.components.count(), u.maintenance_schedules.filter(status="scheduled").count()), ("active", 3, 3))
        self.assertEqual(u.components.get(component_type=self.ct_filter).next_replacement_date, TODAY + timedelta(days=180))


class ReminderTests(MaintBase):
    def make(self, due_in):
        u = self.unit(); MaintenanceSchedule.objects.all().delete()
        c = u.components.get(component_type=self.ct_filter); s = m._new_schedule(c, TODAY + timedelta(days=due_in), "manual"); return u, s

    def run_on(self, offset):
        return m.process_reminders(TODAY + timedelta(days=offset))

    def titles(self):
        return list(Notification.objects.filter(user=self.cuser, notif_type="maintenance").values_list("title", flat=True))

    def test_stage_based_no_duplicates(self):
        u, s = self.make(30)
        self.assertEqual(self.run_on(0)["maintenance_sent"], 1)                     # d30
        self.assertEqual(self.run_on(0)["maintenance_sent"], 0); self.assertEqual(self.run_on(1)["maintenance_sent"], 0)    # rerun / next day: nothing
        self.assertEqual(self.titles().count("Upcoming filter replacement"), 1)
        out = self.run_on(23)                                                       # 7 days before due: d15 skipped while scheduler was idle
        self.assertEqual((out["maintenance_sent"], out["maintenance_recorded"]), (1, 1))
        self.assertEqual(set(s.reminders.values_list("stage", flat=True)), {"d30", "d15", "d7"}); self.assertEqual(s.reminders.filter(notified=False).count(), 1)
        self.run_on(30); self.assertEqual(s.reminders.filter(stage="d0").count(), 1)
        self.assertEqual(self.titles().count("Upcoming filter replacement"), 3)
        self.assertEqual(MaintenanceReminder.objects.filter(schedule=s).count(), 4)

    def test_overdue_notifies_customer_and_owner_once_per_stage(self):
        u, s = self.make(0)
        self.run_on(0); self.run_on(2); self.assertNotIn("Overdue maintenance reminder", self.titles())
        out = self.run_on(3); self.assertEqual(out["overdue_sent"], 1)
        self.run_on(3); self.run_on(4)
        self.assertEqual(self.titles().count("Overdue maintenance reminder"), 1); self.assertTrue(Notification.objects.filter(user=self.owner, title="Overdue maintenance").exists())
        self.run_on(14); self.assertEqual(self.titles().count("Overdue maintenance reminder"), 2)

    def test_only_active_machines_and_open_schedules(self):
        u, s = self.make(5); ms.change_status(u.pk, "deactivated", reason="gone")
        self.assertEqual(self.run_on(0)["maintenance_sent"], 0)
        ms.change_status(u.pk, "active", reason="back"); m.cancel_schedule(s.pk, "x"); self.assertEqual(self.run_on(0)["maintenance_sent"], 0)

    def test_configurable_stages(self):
        from core.models import BusinessProfile
        b = BusinessProfile.get(); b.maintenance_reminder_days = "10,2"; b.save()
        u, s = self.make(10); self.run_on(0); self.assertEqual(set(s.reminders.values_list("stage", flat=True)), {"d10"})

    def test_warranty_reminders(self):
        u = self.unit(); w = u.product_warranty; w.end_date = TODAY + timedelta(days=30); w.save()
        self.assertEqual(self.run_on(0)["warranty_sent"], 1); self.assertEqual(self.run_on(0)["warranty_sent"], 0)
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Warranty expiration reminder").exists()); self.assertTrue(Notification.objects.filter(user=self.owner, title="Upcoming warranty expiration").exists())
        out = self.run_on(23); self.assertEqual((out["warranty_sent"], out["warranty_recorded"]), (1, 1))     # d7 sent, d15 recorded
        self.run_on(30); self.assertEqual(set(w.reminders.values_list("stage", flat=True)), {30, 15, 7, 0})
        self.assertEqual(Notification.objects.filter(user=self.cuser, title="Warranty expiration reminder").count(), 3)
        w.is_voided = True; w.save(); WarrantyReminder.objects.all().delete(); self.assertEqual(self.run_on(0)["warranty_sent"], 0)     # voided: skipped

    def test_long_expired_warranty_ignored(self):
        u = self.unit(); w = u.product_warranty; w.end_date = TODAY - timedelta(days=60); w.save()
        self.assertEqual(self.run_on(0)["warranty_sent"], 0)

    def test_job_reminder_and_management_command(self):
        u = self.unit(); req = svc.create_request(customer=self.cust, ro_unit=u, request_type="inspection", description="x", user=self.owner)
        j = svc.create_job(job_type="inspection", customer=self.cust, ro_unit=u, technician=self.tech, scheduled_date=TODAY, service_request=req, user=self.owner)
        self.assertEqual(self.run_on(0)["job_reminders"], 1); self.assertEqual(self.run_on(0)["job_reminders"], 0)
        call_command("run_reminders")                                                                        # runs end-to-end without error

    def test_failed_email_retry_is_part_of_the_run(self):
        from unittest import mock
        from notifications.models import EmailDeliveryLog
        from notifications.services import send_email
        with mock.patch("notifications.services.EmailMessage.send", side_effect=OSError("down")):
            send_email("a@x.com", "s", "b")
        EmailDeliveryLog.objects.update(next_retry_at=TODAY - timedelta(days=1) if False else __import__("django").utils.timezone.now() - timedelta(minutes=1))
        out = m.process_reminders(TODAY); self.assertEqual((out["emails_retried"], out["emails_delivered"]), (1, 1))


class WarrantyManagementTests(MaintBase):
    def test_status_filters_and_validation(self):
        u = self.unit(); w = u.product_warranty
        qs = lambda st: list(m.warranty_queryset(w.__class__.objects.all(), st))
        self.assertEqual(qs("active"), [w])
        w.end_date = TODAY + timedelta(days=10); w.save(); self.assertEqual(qs("expiring_soon"), [w]); self.assertEqual(qs("active"), [])
        w.end_date = TODAY - timedelta(days=1); w.save(); self.assertEqual(qs("expired"), [w])
        pend = self.unit("SN-P", status="pending_installation", installation_date=None, start_warranty_now=False).product_warranty; self.assertIn(pend, qs("not_started"))
        with self.assertRaises(m.MaintenanceError): m.save_warranty(ro_unit=u, warranty_type="product", start_date=TODAY, end_date=TODAY - timedelta(days=1))
        with self.assertRaises(m.MaintenanceError): m.save_warranty(ro_unit=u, warranty_type="product", start_date=TODAY, end_date=None)
        nw = m.save_warranty(ro_unit=u, warranty_type="component", start_date=TODAY, end_date=TODAY + timedelta(days=90), terms="Pump"); self.assertRegex(nw.warranty_number, r"^WAR-\d{4}-\d{4}$")
        m.void_warranty(nw.pk, "Misuse"); self.assertEqual(m.warranty_queryset(w.__class__.objects.all(), "voided").count(), 1)
        with self.assertRaises(m.MaintenanceError): m.void_warranty(nw.pk, "again")
        with self.assertRaises(m.MaintenanceError): m.void_warranty(w.pk, " ")

    def test_editing_dates_restarts_reminders(self):
        u = self.unit(); w = u.product_warranty; WarrantyReminder.objects.create(warranty=w, stage=30)
        m.save_warranty(warranty=w, ro_unit=u, warranty_type="product", start_date=TODAY, end_date=TODAY + timedelta(days=400)); self.assertEqual(w.reminders.count(), 0)

    def test_component_warranty_counts_for_coverage(self):
        u = self.unit(); w = u.product_warranty; w.end_date = TODAY - timedelta(days=5); w.save()
        self.assertFalse(svc.warranty_summary(u)["covered"])
        m.save_warranty(ro_unit=u, warranty_type="component", start_date=TODAY, end_date=TODAY + timedelta(days=100))
        s = svc.warranty_summary(u); self.assertEqual((s["covered"], s["product_covered"], len(s["components"])), (True, False, 1))


class MaintenanceViewTests(MaintBase):
    def test_rbac_and_pages(self):
        u = self.unit(); s = u.maintenance_schedules.first()
        for who in ("cust1", "tech1"):
            self.client.logout(); self.login(who)
            for n, a in (("component_list", []), ("schedule_list", []), ("warranty_list", []), ("schedule_detail", [s.pk]), ("warranty_create", [])):
                self.assertEqual(self.client.get(reverse(f"maintenance:{n}", args=a)).status_code, 403, (who, n))
            self.assertEqual(self.client.post(reverse("maintenance:run_reminders")).status_code, 403)
        self.client.logout(); self.assertEqual(self.client.get(reverse("maintenance:schedule_list")).status_code, 302)
        self.login("sifan")
        for n, a in (("component_list", []), ("component_create", []), ("component_detail", [self.ct_filter.pk]), ("component_edit", [self.ct_filter.pk]), ("schedule_list", []), ("schedule_detail", [s.pk]),
                     ("warranty_list", []), ("warranty_create", []), ("warranty_detail", [u.product_warranty.pk]), ("warranty_edit", [u.product_warranty.pk])):
            self.assertEqual(self.client.get(reverse(f"maintenance:{n}", args=a)).status_code, 200, n)

    def test_component_master_crud(self):
        self.login("sifan")
        r = self.client.post(reverse("maintenance:component_create"), {"name": "Pump", "standard_interval_days": "730", "warranty_months": "3", "applicable_models": [self.model.pk]})
        ct = ComponentType.objects.get(name="Pump"); self.assertRedirects(r, reverse("maintenance:component_detail", args=[ct.pk])); self.assertEqual(list(ct.applicable_models.all()), [self.model])
        self.assertContains(self.client.post(reverse("maintenance:component_create"), {"name": "pump", "standard_interval_days": "10"}), "already exists")
        self.assertContains(self.client.post(reverse("maintenance:component_create"), {"name": "X", "standard_interval_days": "0"}), "greater than zero")
        self.client.post(reverse("maintenance:component_interval", args=[ct.pk]), {"ro_model": self.model.pk, "interval_days": "400"}); self.assertEqual(ModelComponentInterval.objects.get().interval_days, 400)
        self.client.post(reverse("maintenance:component_interval", args=[ct.pk]), {"ro_model": self.model.pk, "remove": "1"}); self.assertEqual(ModelComponentInterval.objects.count(), 0)
        self.client.post(reverse("maintenance:component_toggle", args=[ct.pk])); ct.refresh_from_db(); self.assertFalse(ct.is_active)

    def test_schedule_actions_and_run_now(self):
        self.login("sifan"); u = self.unit(); s = u.maintenance_schedules.first()
        self.assertContains(self.client.get(reverse("maintenance:schedule_list"), {"bucket": "future", "q": "SN-1"}), s.maintenance_number)
        self.assertEqual(self.client.get(reverse("maintenance:schedule_list"), {"bucket": "overdue", "customer": self.cust.pk, "sort": "due", "dir": "desc"}).status_code, 200)
        self.client.post(reverse("maintenance:schedule_reschedule", args=[s.pk]), {"due_date": (TODAY + timedelta(days=9)).isoformat(), "reason": "Customer asked"}); s.refresh_from_db(); self.assertEqual(s.due_date, TODAY + timedelta(days=9))
        r = self.client.post(reverse("maintenance:run_reminders"), {"next": reverse("maintenance:schedule_list")}); self.assertRedirects(r, reverse("maintenance:schedule_list"))
        self.assertTrue(Notification.objects.filter(user=self.cuser, title="Upcoming filter replacement").exists())
        c = u.components.get(component_type=self.ct_filter)
        self.client.post(reverse("maintenance:unit_component_override", args=[c.pk]), {"interval_days": "60"}); c.refresh_from_db(); self.assertEqual(c.interval_days, 60)
        self.assertContains(self.client.get(reverse("machines:unit_detail", args=[u.pk])), "Installed components")

    def test_warranty_views(self):
        self.login("sifan"); u = self.unit()
        r = self.client.post(reverse("maintenance:warranty_create"), {"ro_unit": u.pk, "warranty_type": "component", "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=50)).isoformat(), "terms": "Pump"})
        from machines.models import Warranty
        w = Warranty.objects.get(warranty_type="component"); self.assertRedirects(r, reverse("maintenance:warranty_detail", args=[w.pk]))
        self.assertContains(self.client.post(reverse("maintenance:warranty_create"), {"ro_unit": u.pk, "warranty_type": "product", "start_date": "2026-05-01", "end_date": "2026-01-01"}), "cannot be before")
        for st in ("active", "expiring_soon", "expired", "not_started", "voided"):
            self.assertEqual(self.client.get(reverse("maintenance:warranty_list"), {"wstatus": st, "q": "WAR"}).status_code, 200)
        self.assertContains(self.client.get(reverse("maintenance:warranty_list"), {"wstatus": "active", "type": "component"}), w.warranty_number)
        self.client.post(reverse("maintenance:warranty_void", args=[w.pk]), {"reason": "Tampered"}); w.refresh_from_db(); self.assertTrue(w.is_voided)

    def test_dashboard_sections(self):
        self.login("sifan"); self.unit(installed=TODAY - timedelta(days=175))
        r = self.client.get(reverse("core:admin_dashboard")); self.assertContains(r, "Upcoming filter replacements"); self.assertContains(r, "Upcoming Filter Replacements"); self.assertContains(r, "Sediment Filter")
