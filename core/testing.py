"""Shared fixtures for the Day 6+ test modules."""
from datetime import date
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.services import create_user
from customers import services as cs
from inventory import services as inv
from machines import services as ms
from masters.models import Product, ProductCategory, ROBrand, ROModel, ServiceMaster, Unit
from service import services as svc

PW = "project123"
TODAY = date.today()


class AquaBase(TestCase):
    def setUp(self):
        mk = lambda u, r, n, m: create_user(username=u, email=f"{u}@x.com", password=PW, role_code=r, full_name=n, mobile=m)
        self.owner, self.tech, self.tech2 = mk("sifan", "owner", "Sifan", "9000000001"), mk("tech1", "technician", "Ravi", "9000000002"), mk("tech2", "technician", "Anil", "9000000005")
        self.cuser, self.cuser2 = mk("cust1", "customer", "Cust One", "9000000003"), mk("cust2", "customer", "Cust Two", "9000000004")
        att = lambda u, n, m: cs.attach_registered_user(u, name=n, mobile=m, address="1 Road", city="Blr", state="KA", pincode="560001")
        self.cust, self.cust2 = att(self.cuser, "Cust One", "9000000003"), att(self.cuser2, "Cust Two", "9000000004")
        brand = ROBrand.objects.create(name="AquaPure")
        self.model = ROModel.objects.create(brand=brand, name="Pure 7L", model_number="AP7", ro_type="ro_uv", warranty_months=12, filter_interval_days=200)
        self.model2 = ROModel.objects.create(brand=brand, name="Compact", model_number="AP5", ro_type="domestic_ro", warranty_months=12, filter_interval_days=200)
        cat, unit = ProductCategory.objects.create(name="Cat"), Unit.objects.create(name="Piece")
        mkp = lambda n, c, t, price, **kw: Product.objects.create(name=n, code=c, category=cat, unit=unit, product_type=t, purchase_price=price / 2, selling_price=price, tax_rate=18, min_stock_level=1, **kw)
        self.ro = mkp("RO 7L", "PRD-RO", "complete_unit", 10000, ro_model=self.model)
        self.memb = mkp("Membrane", "PRD-M", "spare_part", 900)
        self.filt = mkp("Sediment Filter", "PRD-F", "filter", 200)
        self.uv = mkp("UV Lamp", "PRD-UV", "spare_part", 400)
        for p, q in ((self.memb, 10), (self.filt, 10), (self.uv, 10), (self.ro, 3)):
            inv.post_stock(p.pk, txn_type="purchase_inward", qty_in=D(q))
        self.svc_repair = ServiceMaster.objects.create(name="RO Repair", code="REP", standard_charge=350)
        self.svc_filter = ServiceMaster.objects.create(name="Filter Replacement", code="FILT", standard_charge=250)
        self.svc_inst = ServiceMaster.objects.create(name="RO Installation", code="INST", standard_charge=500)

    def stock(self, p):
        p.refresh_from_db(); return p.current_stock

    def unit(self, serial="SN-1", cust=None, model=None, installed=None, **kw):
        d = dict(customer=cust or self.cust, ro_model=model or self.model, serial_number=serial, installation_address="1 Road", purchase_date=installed or TODAY,
                 installation_date=installed or TODAY, status="active", start_warranty_now=True)
        d.update(kw)
        return ms.register_unit(**d)

    def completed_job(self, unit, jtype="filter_replacement", parts=(), services=None, coverage_paid=True, tech=None):
        """Drive a job through the full technician + owner workflow."""
        tech = tech or self.tech
        req = svc.create_request(customer=unit.customer, ro_unit=unit, request_type={"filter_replacement": "filter_replacement", "repair": "repair"}.get(jtype, "inspection"), description="Service", user=self.owner)
        if req.coverage == "pending":
            svc.decide_coverage(req.pk, "paid" if coverage_paid else "warranty", user=self.owner)
        job = svc.create_job(job_type=jtype, customer=unit.customer, ro_unit=unit, technician=tech, scheduled_date=TODAY, service_request=req, user=self.owner)
        svc.technician_action(job.pk, tech, "accept"); svc.technician_action(job.pk, tech, "start")
        svc.save_work(job.pk, tech, inspection_notes="", diagnosis="Worn filter", work_performed="Replaced", service_notes="", completion_remarks="Done", service_ids=[(services or self.svc_filter).pk])
        for p, q, comp in parts:
            svc.add_spare_part(job.pk, tech, p, D(q), comp)
        svc.record_confirmation(job.pk, tech, mode="confirmed", name="Customer")
        svc.submit_for_review(job.pk, tech)
        job, report = svc.complete_job(job.pk, user=self.owner)
        return job

    def login(self, who):
        self.client.post(reverse("accounts:login"), {"identifier": who, "password": PW})
