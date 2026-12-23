from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.services import create_user
from audit.models import AuditLog
from customers.models import Customer
from masters.models import Product, ProductCategory, ROBrand, ROModel, ServiceMaster, Supplier, Unit

PW = "project123"


class Base(TestCase):
    def setUp(self):
        self.owner = create_user(username="sifan", email="sifan@x.com", password=PW, role_code="owner", full_name="Sifan", mobile="9000000001")
        self.tech = create_user(username="tech1", email="t1@x.com", password=PW, role_code="technician", full_name="Tech", mobile="9000000002")
        self.cuser = create_user(username="c@x.com", email="c@x.com", password=PW, role_code="customer", full_name="Cust", mobile="9000000003")
        self.client.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW})
        self.cat = ProductCategory.objects.create(name="Filters")
        self.unit = Unit.objects.create(name="Piece")
        self.brand = ROBrand.objects.create(name="AquaPure")


class MasterTests(Base):
    def test_all_master_pages_render_for_owner(self):
        for k in ("brand", "model", "category", "product", "unit", "service", "supplier"):
            self.assertEqual(self.client.get(reverse(f"masters:{k}_list")).status_code, 200, k)
            self.assertEqual(self.client.get(reverse(f"masters:{k}_create")).status_code, 200, k)

    def test_rbac_other_roles_blocked(self):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"identifier": "tech1", "password": PW})
        for k in ("brand", "product", "service"):
            self.assertEqual(self.client.get(reverse(f"masters:{k}_list")).status_code, 403)
            self.assertEqual(self.client.post(reverse(f"masters:{k}_create"), {"name": "x"}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("masters:brand_list")).status_code, 302)

    def test_brand_crud_unique_and_toggle(self):
        r = self.client.post(reverse("masters:brand_create"), {"name": "HydroMax", "contact_info": "x"})
        b = ROBrand.objects.get(name="HydroMax")
        self.assertRedirects(r, reverse("masters:brand_detail", args=[b.pk]))
        r = self.client.post(reverse("masters:brand_create"), {"name": "hydromax"})
        self.assertContains(r, "already exists")
        self.client.post(reverse("masters:brand_edit", args=[b.pk]), {"name": "HydroMax 2"})
        b.refresh_from_db(); self.assertEqual(b.name, "HydroMax 2")
        self.client.post(reverse("masters:brand_toggle", args=[b.pk]))
        b.refresh_from_db(); self.assertFalse(b.is_active)
        self.assertTrue(AuditLog.objects.filter(module="brand", action="deactivated").exists())
        self.assertEqual(self.client.get(reverse("masters:brand_toggle", args=[b.pk])).status_code, 405)  # no delete/toggle via GET

    def test_model_requires_fields_and_unique_number(self):
        data = {"brand": self.brand.pk, "name": "M1", "model_number": "ap-1", "ro_type": "ro_uv", "warranty_months": 12, "filter_interval_days": 180}
        self.assertEqual(self.client.post(reverse("masters:model_create"), data).status_code, 302)
        self.assertEqual(ROModel.objects.get().model_number, "AP-1")
        self.assertContains(self.client.post(reverse("masters:model_create"), data), "already exists")
        self.assertContains(self.client.post(reverse("masters:model_create"), {**data, "model_number": "X", "ro_type": "bad"}), "Choose a valid")

    def _product(self, **kw):
        d = {"name": "Sediment Filter", "category": self.cat.pk, "product_type": "filter", "unit": self.unit.pk, "purchase_price": "60", "selling_price": "150",
             "tax_rate": "18", "opening_stock": "10", "min_stock_level": "4", "reorder_level": "6"}
        d.update(kw)
        return self.client.post(reverse("masters:product_create"), d)

    def test_product_autocode_stock_and_validation(self):
        self._product()
        p = Product.objects.get()
        self.assertEqual(p.code, "PRD-0001"); self.assertEqual(p.current_stock, Decimal("10")); self.assertEqual(p.stock_status, "In Stock")
        self._product(name="Second")
        self.assertEqual(Product.objects.latest("id").code, "PRD-0002")
        self.assertContains(self._product(code="prd-0001"), "already exists")
        self.assertContains(self._product(name="Neg", selling_price="-5"), "at least")
        self.assertContains(self._product(name="Bad", purchase_price="abc"), "valid number")
        self.assertContains(self._product(name="Tax", tax_rate="150"), "at most")
        self.assertContains(self._product(name="Reo", reorder_level="1"), "Reorder level")
        self.assertEqual(Product.objects.count(), 2)

    def test_product_edit_keeps_stock_and_audits_price_change(self):
        self._product()
        p = Product.objects.get()
        d = {"name": "Sediment Filter", "category": self.cat.pk, "product_type": "filter", "unit": self.unit.pk, "purchase_price": "60", "selling_price": "175",
             "tax_rate": "18", "opening_stock": "999", "min_stock_level": "4", "reorder_level": "6", "code": "HACK"}
        self.client.post(reverse("masters:product_edit", args=[p.pk]), d)
        p.refresh_from_db()
        self.assertEqual(p.selling_price, Decimal("175")); self.assertEqual(p.code, "PRD-0001")
        self.assertEqual((p.opening_stock, p.current_stock), (Decimal("10"), Decimal("10")))  # not editable
        upd = AuditLog.objects.get(module="product", action="updated")
        self.assertEqual(set(upd.updated_values), {"selling_price"})  # no spurious diffs (60 vs 60.00)
        e = AuditLog.objects.get(action="price_changed")
        self.assertEqual(e.previous_values["selling_price"], "150.00"); self.assertEqual(e.updated_values["selling_price"], "175.00")

    def test_product_list_filters_and_stock_status(self):
        self._product(name="Low one", opening_stock="3")
        self._product(name="Out one", opening_stock="0")
        self._product(name="Fine one", opening_stock="50")
        url = reverse("masters:product_list")
        self.assertContains(self.client.get(url, {"stock": "low"}), "Low one"); self.assertNotContains(self.client.get(url, {"stock": "low"}), "Fine one")
        self.assertContains(self.client.get(url, {"stock": "out"}), "Out one")
        self.assertContains(self.client.get(url, {"q": "fine", "category": self.cat.pk, "sort": "price", "dir": "desc"}), "Fine one")

    def test_product_image_validation(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        bad = SimpleUploadedFile("x.png", b"not an image", content_type="image/png")
        d = {"name": "Img", "category": self.cat.pk, "product_type": "filter", "unit": self.unit.pk, "purchase_price": "1", "selling_price": "2", "tax_rate": "0", "image": bad}
        self.assertContains(self.client.post(reverse("masters:product_create"), d), "does not match")
        exe = SimpleUploadedFile("x.exe", b"MZ", content_type="application/octet-stream")
        d["image"] = exe
        self.assertContains(self.client.post(reverse("masters:product_create"), d), "Unsupported file type")

    def test_xss_escaped_in_list(self):
        self.client.post(reverse("masters:brand_create"), {"name": "<script>alert(1)</script>"})
        r = self.client.get(reverse("masters:brand_list"))
        self.assertNotContains(r, "<script>alert(1)</script>"); self.assertContains(r, "&lt;script&gt;")

    def test_service_master_multi_and_supplier_validation(self):
        r = self.client.post(reverse("masters:service_create"), {"name": "Svc", "code": "svc1", "standard_charge": "300", "estimated_duration_minutes": "45",
                                                                  "applicable_ro_types": ["ro_uv", "bogus"], "show_on_website": "on"})
        s = ServiceMaster.objects.get()
        self.assertEqual((s.code, s.applicable_ro_types), ("SVC1", "ro_uv"))
        self.assertContains(self.client.post(reverse("masters:supplier_create"), {"name": "S", "mobile": "123", "gstin": "BAD"}), "valid 10-digit")
        self.assertContains(self.client.post(reverse("masters:supplier_create"), {"name": "S", "gstin": "BAD"}), "GSTIN must be")
        self.client.post(reverse("masters:supplier_create"), {"name": "S", "mobile": "9845012345", "gstin": "29ABCDE1234F1Z5"})
        self.assertTrue(Supplier.objects.filter(name="S").exists())

    def test_inactive_master_not_offered_in_dropdowns(self):
        ROBrand.objects.create(name="Dead", is_active=False)
        self.assertNotContains(self.client.get(reverse("masters:model_create")), "Dead")


class CustomerTests(Base):
    D = {"name": "Walk In", "mobile": "9811111111", "email": "walk@x.com", "address": "A", "city": "B", "state": "C", "pincode": "560001"}

    def test_create_and_duplicates(self):
        r = self.client.post(reverse("customers:customer_create"), self.D)
        c = Customer.objects.get(mobile="9811111111")
        self.assertRedirects(r, reverse("customers:customer_detail", args=[c.pk]))
        self.assertRegex(c.customer_id, r"^CUS-\d{4}-\d{4}$")
        self.assertContains(self.client.post(reverse("customers:customer_create"), {**self.D, "email": "o@x.com"}), "mobile number already exists")
        self.assertContains(self.client.post(reverse("customers:customer_create"), {**self.D, "mobile": "9822222222", "email": "WALK@x.com"}), "email already exists")
        self.assertContains(self.client.post(reverse("customers:customer_create"), {**self.D, "mobile": "123"}), "valid 10-digit")

    def test_blank_emails_allowed_multiple(self):
        for m in ("9811111111", "9822222222"):
            self.client.post(reverse("customers:customer_create"), {**self.D, "mobile": m, "email": ""})
        self.assertEqual(Customer.objects.filter(email__isnull=True).count(), 2)

    def test_create_with_login_and_edit_sync_and_toggle(self):
        d = {**self.D, "create_login": "on", "password": "custpass123", "confirm_password": "custpass123"}
        self.client.post(reverse("customers:customer_create"), d)
        c = Customer.objects.get(mobile="9811111111")
        self.assertIsNotNone(c.user); self.assertEqual(c.user.role_code, "customer")
        self.client.post(reverse("customers:customer_edit", args=[c.pk]), {**self.D, "name": "Renamed", "city": "Mysuru"})
        c.refresh_from_db(); self.assertEqual(c.user.profile.full_name, "Renamed"); self.assertEqual(c.user.profile.city, "Mysuru")
        self.client.post(reverse("customers:customer_toggle", args=[c.pk]))
        c.refresh_from_db(); self.assertFalse(c.user.is_active)

    def test_login_requires_email_and_strong_password(self):
        r = self.client.post(reverse("customers:customer_create"), {**self.D, "email": "", "create_login": "on", "password": "short", "confirm_password": "short"})
        self.assertContains(r, "Email is required to create"); self.assertContains(r, "Password must")

    def test_search_filter_sort(self):
        self.client.post(reverse("customers:customer_create"), self.D)
        for q in ("Walk", "9811111111", "walk@x.com", "CUS-"):
            self.assertContains(self.client.get(reverse("customers:customer_list"), {"q": q}), "Walk In")
        self.assertNotContains(self.client.get(reverse("customers:customer_list"), {"status": "inactive"}), "Walk In")
        self.assertEqual(self.client.get(reverse("customers:customer_list"), {"sort": "name", "dir": "desc", "date_from": "2020-01-01"}).status_code, 200)

    def test_customer_cannot_access_customer_admin(self):
        self.client.logout(); self.client.post(reverse("accounts:login"), {"identifier": "c@x.com", "password": PW})
        self.assertEqual(self.client.get(reverse("customers:customer_list")).status_code, 403)

    def test_registration_creates_customer_and_links_walkin(self):
        reg = {"full_name": "Self Reg", "email": "self@x.com", "mobile": "9833333333", "address": "A", "city": "B", "state": "C", "pincode": "560001",
               "password": "abcdef1234", "confirm_password": "abcdef1234"}
        self.client.logout()
        self.client.post(reverse("accounts:register"), reg)
        self.assertEqual(Customer.objects.get(mobile="9833333333").user.email, "self@x.com")
        # walk-in then registers with same mobile -> linked, not duplicated
        Customer.objects.create(customer_id="CUS-X", name="Old", mobile="9844444444", address="a", city="b", state="c", pincode="560001")
        self.client.post(reverse("accounts:register"), {**reg, "email": "old@x.com", "mobile": "9844444444"})
        self.assertEqual(Customer.objects.filter(mobile="9844444444").count(), 1)
        self.assertEqual(Customer.objects.get(mobile="9844444444").user.email, "old@x.com")
        # already-linked mobile rejected
        self.assertContains(self.client.post(reverse("accounts:register"), {**reg, "email": "z@x.com"}), "already registered")

    def test_profile_edit_syncs_customer(self):
        from customers.services import customer_for_user
        customer_for_user(self.cuser)
        self.client.logout(); self.client.post(reverse("accounts:login"), {"identifier": "c@x.com", "password": PW})
        self.client.post(reverse("accounts:profile"), {"full_name": "Cust New", "email": "c@x.com", "mobile": "9000000003", "city": "Pune", "address": "Z", "state": "MH", "pincode": "411001"})
        c = Customer.objects.get(user=self.cuser); self.assertEqual((c.name, c.city), ("Cust New", "Pune"))


class TechnicianAndPublicTests(Base):
    def test_technician_list(self):
        r = self.client.get(reverse("accounts:technician_list"), {"q": "tech"})
        self.assertContains(r, "TEC-"); self.assertNotContains(r, "sifan@x.com")

    def test_public_pages_anonymous(self):
        self.client.logout()
        ServiceMaster.objects.create(name="Visible Svc", code="V1", standard_charge=100)
        ServiceMaster.objects.create(name="Hidden Svc", code="H1", standard_charge=100, show_on_website=False)
        ServiceMaster.objects.create(name="Inactive Svc", code="I1", standard_charge=100, is_active=False)
        for n in ("home", "about", "services", "how_it_works", "contact"):
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        r = self.client.get(reverse("services"))
        self.assertContains(r, "Visible Svc"); self.assertNotContains(r, "Hidden Svc"); self.assertNotContains(r, "Inactive Svc")
        self.assertContains(self.client.get(reverse("home")), "Book a Service")

    def test_service_price_change_reflects_on_public_site(self):
        s = ServiceMaster.objects.create(name="Svc", code="S1", standard_charge=100)
        self.client.post(reverse("masters:service_edit", args=[s.pk]), {"name": "Svc", "code": "S1", "standard_charge": "999", "estimated_duration_minutes": "60", "show_on_website": "on"})
        self.client.logout()
        self.assertContains(self.client.get(reverse("services")), "999")

    def test_enquiry_flow_validation_honeypot_and_owner_view(self):
        self.client.logout()
        url = reverse("contact")
        self.assertContains(self.client.post(url, {"name": "", "email": "bad", "subject": "", "message": ""}), "valid email")
        from core.models import ContactEnquiry
        self.client.post(url, {"name": "Bot", "email": "b@x.com", "subject": "s", "message": "m", "website": "spam"})
        self.assertEqual(ContactEnquiry.objects.count(), 0)
        r = self.client.post(url, {"name": "Visitor", "email": "v@x.com", "subject": "Need service", "message": "Hello"})
        self.assertRedirects(r, url); self.assertEqual(ContactEnquiry.objects.count(), 1)
        self.client.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW})
        self.assertContains(self.client.get(reverse("core:enquiry_list")), "Need service")
        self.assertTrue(self.owner.notifications.filter(notif_type="enquiry").exists())
        e = ContactEnquiry.objects.get()
        self.client.post(reverse("core:enquiry_toggle", args=[e.pk])); e.refresh_from_db(); self.assertTrue(e.is_handled)

    def test_enquiry_rate_limit(self):
        from django.core.cache import cache
        cache.clear(); self.client.logout()
        for i in range(6):
            self.client.post(reverse("contact"), {"name": "V", "email": "v@x.com", "subject": f"s{i}", "message": "m"})
        from core.models import ContactEnquiry
        self.assertEqual(ContactEnquiry.objects.count(), 5)

    def test_dashboard_real_values(self):
        Product.objects.create(name="P", code="PRD-9", category=self.cat, unit=self.unit, product_type="filter", purchase_price=100, selling_price=150,
                               current_stock=2, min_stock_level=5)
        r = self.client.get(reverse("core:admin_dashboard"))
        self.assertContains(r, "₹200.00"); self.assertContains(r, "Low stock alerts"); self.assertContains(r, "PRD-9")

    def test_sidebar_shows_built_modules_only(self):
        r = self.client.get(reverse("core:admin_dashboard"))
        self.assertContains(r, reverse("masters:product_list")); self.assertContains(r, reverse("customers:customer_list"))
        self.assertContains(r, reverse("sales:sale_list")); self.assertContains(r, reverse("service:job_list")); self.assertContains(r, reverse("reports:index")); self.assertNotContains(r, "/ai-insights/")
