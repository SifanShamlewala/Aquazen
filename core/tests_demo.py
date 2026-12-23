"""Integration test on the full demo database: every screen, report and chart must work with realistic data."""
from django.core.management import call_command
from django.test import TestCase
from django.urls import get_resolver, reverse

from billing.models import Invoice
from inventory.services import check_integrity
from machines.models import ROUnit
from reports.registry import REGISTRY

PW = "project123"


def walk(patterns, prefix="", ns=""):
    """Yield (url_path, name) for every route; path converters replaced with sample values."""
    import re
    from django.urls import URLPattern, URLResolver
    for p in patterns:
        route = prefix + str(p.pattern)
        if isinstance(p, URLResolver):
            yield from walk(p.url_patterns, route, ns)
        elif isinstance(p, URLPattern):
            path = re.sub(r"<int:\w+>", "1", route)
            path = re.sub(r"<slug:key>", "sales_range", path)
            path = re.sub(r"<slug:\w+>", "payment", path)
            path = re.sub(r"<str:\w+>", "pdf", path)
            yield "/" + path, (p.name or "")


class DemoDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def login(self, who):
        self.client.logout()
        self.assertEqual(self.client.post(reverse("accounts:login"), {"identifier": who, "password": PW}).status_code, 302, who)

    def test_data_is_complete_and_consistent(self):
        from customers.models import Customer
        from sales.models import Sale
        self.assertEqual(check_integrity(), [])
        self.assertEqual((Sale.objects.count(), Customer.objects.count(), ROUnit.objects.count()), (6, 6, 6))
        statuses = set(Invoice.objects.values_list("status", flat=True)); self.assertTrue({"paid", "overdue", "partially_paid", "issued"} <= statuses)
        for inv in Invoice.objects.exclude(status="cancelled"):
            paid = sum(p.amount for p in inv.payments.filter(status="success"))
            self.assertEqual(inv.paid_amount, paid, inv.invoice_number)
            self.assertEqual(inv.outstanding, max(inv.grand_total - paid - inv.adjustment_amount, 0))
        self.assertEqual(call_command("seed_demo", verbosity=0), None)                      # idempotent: no duplicates
        self.assertEqual(Sale.objects.count(), 6)

    def test_demo_logins_for_every_role(self):
        for who, home in (("sifan", "core:admin_dashboard"), ("tech1", "core:technician_dashboard"), ("tech2", "core:technician_dashboard"), ("tech3", "core:technician_dashboard"),
                          ("customer1", "core:customer_dashboard"), ("priya@example.com", "core:customer_dashboard"), ("karthik@example.com", "core:customer_dashboard")):
            self.login(who); self.assertEqual(self.client.get(reverse(home)).status_code, 200, who)

    def test_owner_can_open_every_get_screen_without_errors(self):
        self.login("sifan"); n = 0
        skip = ("/accounts/logout/", "/static/", "/media/")
        for path, name in walk(get_resolver().url_patterns):
            if any(path.startswith(s) for s in skip) or "<" in path:
                continue
            r = self.client.get(path)
            self.assertLess(r.status_code, 500, path); n += 1
            if r.status_code == 200 and "text/html" in r["Content-Type"]:
                self.assertNotIn(b"Traceback", r.content, path)
        self.assertGreater(n, 120)

    def test_every_report_and_export_on_demo_data(self):
        self.login("sifan")
        for key in REGISTRY:
            self.assertEqual(self.client.get(reverse("reports:run", args=[key])).status_code, 200, key)
        for key in ("payment_collection", "stock_valuation", "outstanding_payments", "sales_range", "job_performance"):
            self.assertTrue(self.client.get(reverse("reports:export", args=[key, "pdf"])).content.startswith(b"%PDF"), key)
            self.assertEqual(self.client.get(reverse("reports:export", args=[key, "xlsx"])).status_code, 200, key)

    def test_dashboards_show_real_numbers(self):
        self.login("sifan"); r = self.client.get(reverse("core:admin_dashboard"))
        stats = dict((l, v) for l, v, *_ in r.context["stats"])
        self.assertEqual((stats["Total Customers"], stats["Total Technicians"], stats["Registered RO Units"], stats["Active RO Units"], stats["Total Sales"]), (6, 3, 6, 4, 6))
        self.assertGreater(stats["Pending Service Requests"], 0); self.assertGreater(stats["Pending Payments"], 0)
        charts = {c["id"]: c for c in r.context["charts"]}
        self.assertGreater(sum(charts["c_sales"]["sets"][0]["data"]), 0); self.assertGreater(sum(charts["c_pay"]["sets"][0]["data"]), 0); self.assertTrue(charts["c_tech"]["labels"])
        self.assertContains(r, "Low stock alerts"); self.assertContains(r, "Pending technician assignments")

    def test_customer_portal_with_demo_data(self):
        self.login("customer1")
        for n in ("units", "maintenance", "warranties", "requests", "history", "purchases", "invoices", "payments"):
            self.assertEqual(self.client.get(reverse(f"portal:{n}")).status_code, 200, n)
        self.assertContains(self.client.get(reverse("portal:history")), "Replaced RO membrane")
        self.assertContains(self.client.get(reverse("portal:units")), "AQU-UNIT-")

    def test_technician_sees_only_own_demo_jobs(self):
        self.login("tech3"); r = self.client.get(reverse("service:my_jobs"))
        from service.models import ServiceJob
        mine = ServiceJob.objects.filter(technician__username="tech3"); others = ServiceJob.objects.exclude(technician__username="tech3")
        for j in mine:
            self.assertContains(r, j.job_number)
        for j in others:
            self.assertNotContains(r, j.job_number); self.assertEqual(self.client.get(reverse("service:my_job_detail", args=[j.pk])).status_code, 404)

    def test_global_search(self):
        self.login("sifan")
        r = self.client.get(reverse("core:search"), {"q": "Rahul"}); self.assertContains(r, "Customers"); self.assertContains(r, "Rahul Verma")
        self.assertContains(self.client.get(reverse("core:search"), {"q": "AP5-0002"}), "RO units")
        self.assertContains(self.client.get(reverse("core:search"), {"q": "INV-"}), "Invoices")
        self.assertContains(self.client.get(reverse("core:search"), {"q": "a"}), "at least 2"); self.assertContains(self.client.get(reverse("core:search"), {"q": "zzzzqq"}), "Nothing found")
        self.client.logout(); self.login("customer1"); self.assertEqual(self.client.get(reverse("core:search"), {"q": "Rahul"}).status_code, 403)
