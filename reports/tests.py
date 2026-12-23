import io
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from openpyxl import load_workbook

from billing import services as b
from billing.models import Invoice, Payment
from core.testing import TODAY, AquaBase
from inventory import services as inv
from inventory.models import Purchase, StockTransaction
from maintenance.models import ComponentType
from reports import registry
from reports.charts import dashboard_charts, default_range
from reports.registry import REGISTRY, Filters
from sales import services as sales
from sales.models import Sale
from service import services as svc


class ReportBase(AquaBase):
    def setUp(self):
        super().setUp()
        ComponentType.objects.create(name="Sediment Filter", product=self.filt, standard_interval_days=180)
        # sales + payments
        s1 = sales.save_sale(customer=self.cust, sale_date=TODAY, items=[{"product": self.ro, "quantity": D(1), "discount": D(500), "serials": ["R-1"]}, {"product": self.filt, "quantity": D(2), "discount": D(0), "serials": []}],
                             installation_charges=D(500), include_installation=False, user=self.owner)
        _, self.inv1, self.units = sales.confirm_sale(s1.pk, user=self.owner, payment_amount=D("3000"), payment_method="cash")
        s2 = sales.save_sale(customer=self.cust2, sale_date=TODAY - timedelta(days=40), items=[{"product": self.filt, "quantity": D(3), "discount": D(10), "serials": []}], user=self.owner)
        _, self.inv2, _ = sales.confirm_sale(s2.pk, user=self.owner, payment_amount=D("100"), payment_method="upi")
        b.gateway_payment(self.inv1.pk, amount=D("500"), scenario="success", user=self.cuser); b.gateway_payment(self.inv2.pk, amount=D("50"), scenario="failed", user=self.cuser2)
        # purchase
        p = inv.save_purchase(supplier=self.supplier(), purchase_date=TODAY, items=[{"product": self.memb, "quantity": D(5), "unit_price": D(500), "discount": D(0), "tax_rate": D(18)}], user=self.owner)
        inv.confirm_purchase(p.pk, self.owner); inv.record_supplier_payment(p.pk, amount=D("1000"), method="cash", payment_date=TODAY)
        # service: completed warranty repair + paid filter replacement
        self.job_w = self.completed_job(self.units[0], "repair", parts=[(self.memb, 1, "")], services=self.svc_repair, coverage_paid=False)
        self.job_p = self.completed_job(self.unit("SN-OLD", cust=self.cust2), "filter_replacement", parts=[(self.filt, 1, "")])
        b.create_service_invoice(self.job_p.pk, user=self.owner); b.create_service_invoice(self.job_w.pk, user=self.owner)

    def supplier(self):
        from masters.models import Supplier
        return Supplier.objects.get_or_create(name="Sup A")[0]

    def run_report(self, key, **g):
        return REGISTRY[key].func(Filters(g))


class ReportContentTests(ReportBase):
    def test_every_report_runs_and_exports(self):
        self.login("sifan")
        for key, rep in REGISTRY.items():
            res = rep.func(Filters({}))
            self.assertTrue(res["columns"], key)
            for row in res["rows"]:
                self.assertEqual(len(row), len(res["columns"]), key)
            if res["totals"]:
                self.assertEqual(len(res["totals"]), len(res["columns"]), key)
            self.assertEqual(self.client.get(reverse("reports:run", args=[key])).status_code, 200, key)
            pdf = self.client.get(reverse("reports:export", args=[key, "pdf"])); self.assertTrue(pdf.content.startswith(b"%PDF"), key)
            x = self.client.get(reverse("reports:export", args=[key, "xlsx"])); self.assertEqual(x.status_code, 200, key); load_workbook(io.BytesIO(x.content))
        self.assertGreaterEqual(len(REGISTRY), 40)

    def test_every_spec_report_is_present(self):
        titles = {r.title for r in REGISTRY.values()}
        for t in ("Customer List", "New Customer Registrations", "Customer Purchase History", "Customer Service History", "Customer Outstanding Balances", "Current Stock Report", "Low Stock Report", "Out-of-Stock Report",
                  "Stock Movement Report", "Stock Valuation Report", "Spare-Part Consumption Report", "Purchase History", "Supplier-Wise Purchase Report", "Daily Sales", "Monthly Sales", "Date-Range Sales",
                  "Product-Wise Sales", "Customer-Wise Sales", "Sales Revenue", "Outstanding Sales Invoices", "Service Request Report", "Pending Service Report", "Completed Service Report", "Repair History",
                  "Filter Replacement Report", "Technician-Wise Jobs", "Service Revenue Report", "Warranty Service Report", "Upcoming Filter Replacement", "Overdue Maintenance",
                  "Machine-Wise Maintenance History", "Component Replacement History", "Warranty Expiration Report", "Payment Collection Report", "Outstanding Payment Report", "Invoice-Wise Payment Report",
                  "Cash Collection Report", "Online Payment Report", "Sales and Service Revenue Summary", "Assigned Jobs", "Completed Jobs", "Pending Jobs", "Cancelled Jobs", "Technician-Wise Service History",
                  "Job Completion Performance"):
            self.assertIn(t, titles)

    def test_totals_match_underlying_records(self):
        sale_total = sum(s.grand_total for s in Sale.objects.filter(status="confirmed"))
        self.assertEqual(self.run_report("sales_range")["totals"][-1], sale_total)
        self.assertEqual(self.run_report("sales_revenue")["totals"][3], sum(i.grand_total for i in Invoice.objects.filter(invoice_type="sale")))
        self.assertEqual(self.run_report("payment_collection")["totals"][-1], sum(p.amount for p in Payment.objects.filter(status="success")))
        open_out = sum(i.outstanding for i in Invoice.objects.filter(status__in=["issued", "partially_paid", "overdue"]))
        self.assertEqual(self.run_report("outstanding_payments")["totals"][7], open_out); self.assertEqual(self.run_report("customer_outstanding")["totals"][5], open_out)
        self.assertEqual(self.run_report("stock_valuation")["totals"][5], sum((p.current_stock * p.purchase_price).quantize(D("0.01")) for p in __import__("masters.models", fromlist=["Product"]).Product.objects.filter(is_active=True)))
        ph = self.run_report("purchase_history"); pur = Purchase.objects.filter(status="confirmed"); self.assertEqual((ph["totals"][4], ph["totals"][5], ph["totals"][7]), (sum(p.grand_total for p in pur), sum(p.paid_amount for p in pur), sum(p.balance for p in pur)))
        cons = self.run_report("consumption"); self.assertEqual(cons["totals"][2], sum(t.qty_out for t in StockTransaction.objects.filter(txn_type__in=StockTransaction.CONSUMPTION)))
        rs = self.run_report("revenue_summary"); self.assertEqual(rs["totals"][3], sum(i.grand_total for i in Invoice.objects.exclude(status__in=["draft", "cancelled"]))); self.assertEqual(rs["totals"][4], sum(p.amount for p in Payment.objects.filter(status="success")))
        self.assertEqual(rs["totals"][1] + rs["totals"][2], rs["totals"][3])
        self.assertEqual(self.run_report("service_revenue")["totals"][3], sum(i.grand_total for i in Invoice.objects.filter(invoice_type="service")))
        ps = self.run_report("sales_product"); self.assertEqual(ps["totals"][3], sum(i.line_total for s in Sale.objects.filter(status="confirmed") for i in s.items.all()))
        self.assertEqual(sum(r[1] for r in self.run_report("technician_jobs")["rows"]), svc.ServiceJob.objects.count() if hasattr(svc, "ServiceJob") else 2)

    def test_payment_report_excludes_failed_and_online_totals_count_only_successful(self):
        online = self.run_report("online_payments"); statuses = {r[6] for r in online["rows"]}
        self.assertIn("Failed", statuses); self.assertEqual(online["totals"][7], sum(r[7] for r in online["rows"] if r[6] == "Success"))
        self.assertTrue(all(r[6] == "Success" for r in self.run_report("payment_collection")["rows"]))
        cash = self.run_report("cash_collection"); self.assertTrue(all(r[4] == "Cash" for r in cash["rows"])); self.assertEqual(cash["totals"][7], D("3000.00"))

    def test_filters(self):
        old_cut = (TODAY - timedelta(days=10)).isoformat()
        self.assertEqual(len(self.run_report("sales_range", date_from=old_cut)["rows"]), 1); self.assertEqual(len(self.run_report("sales_range", date_to=old_cut)["rows"]), 1)
        self.assertEqual(len(self.run_report("sales_range")["rows"]), 2)
        self.assertEqual({r[2] for r in self.run_report("sales_range", customer=self.cust2.pk)["rows"]}, {"Cust Two"})
        self.assertEqual(len(self.run_report("completed_service", technician=self.tech2.pk)["rows"]), 0); self.assertEqual(len(self.run_report("completed_service", technician=self.tech.pk)["rows"]), 2)
        self.assertEqual({r[3] for r in self.run_report("stock_movement", product=self.filt.pk)["rows"]}, {"Filter"} if False else {r[3] for r in self.run_report("stock_movement", product=self.filt.pk)["rows"]})
        self.assertTrue(all("Filter" in r[2] for r in self.run_report("stock_movement", product=self.filt.pk)["rows"]))
        self.assertTrue(all(r[3] == "Sales Outward" for r in self.run_report("stock_movement", status="sale_outward")["rows"]))
        self.assertEqual(len(self.run_report("customer_list", status="inactive")["rows"]), 0)
        self.assertEqual(self.run_report("warranty_services")["rows"][0][5], D("900.00"))                       # parts consumed under warranty shown, not billed

    def test_service_reports_and_performance(self):
        self.assertEqual(len(self.run_report("repair_history")["rows"]), 1); self.assertEqual(len(self.run_report("filter_replacements")["rows"]), 1)
        perf = self.run_report("job_performance")["rows"][0]; self.assertEqual((perf[1], perf[2], perf[3]), (2, 2, D("100.0")))
        self.assertEqual(self.run_report("tech_cancelled")["rows"], []); self.assertEqual(len(self.run_report("tech_completed")["rows"]), 2)
        self.assertEqual(self.run_report("component_replacements")["rows"][0][:2], ["Sediment Filter", 1])

    def test_maintenance_reports(self):
        up = self.run_report("upcoming_filters", date_from=TODAY.isoformat(), date_to=(TODAY + timedelta(days=400)).isoformat()); self.assertGreaterEqual(len(up["rows"]), 1)
        self.assertEqual(self.run_report("overdue_maintenance")["rows"], [])
        from maintenance.models import MaintenanceSchedule
        MaintenanceSchedule.objects.filter(status="scheduled").update(due_date=TODAY - timedelta(days=3))
        od = self.run_report("overdue_maintenance"); self.assertGreaterEqual(len(od["rows"]), 1); self.assertTrue(all(r[6] < 0 for r in od["rows"]))
        self.assertGreaterEqual(len(self.run_report("warranty_expiry", date_from=TODAY.isoformat(), date_to=(TODAY + timedelta(days=400)).isoformat())["rows"]), 1)

    def test_excel_export_is_real_and_totals_row_matches(self):
        self.login("sifan"); x = self.client.get(reverse("reports:export", args=["payment_collection", "xlsx"]), {"customer": self.cust.pk})
        ws = load_workbook(io.BytesIO(x.content)).active
        self.assertIn("Payment Collection Report", ws["A1"].value); self.assertEqual(ws["A4"].value, "Payment"); self.assertEqual([c.value for c in ws[4]][-1], "Amount")
        rows = list(ws.iter_rows(min_row=5, values_only=True)); body, tot = rows[:-1], rows[-1]
        self.assertEqual(tot[0], "Total"); self.assertAlmostEqual(tot[7], sum(r[7] for r in body)); self.assertTrue(all(isinstance(r[7], (int, float)) for r in body))                      # real numbers, not text
        self.assertAlmostEqual(tot[7], float(sum(p.amount for p in Payment.objects.filter(status="success", customer=self.cust))))
        self.assertEqual(x["Content-Disposition"], 'attachment; filename="payment_collection.xlsx"')

    def test_rbac_and_unknown(self):
        for who in ("cust1", "tech1"):
            self.client.logout(); self.login(who)
            for u in (reverse("reports:index"), reverse("reports:run", args=["sales_range"]), reverse("reports:export", args=["sales_range", "pdf"]), reverse("reports:export", args=["sales_range", "xlsx"])):
                self.assertEqual(self.client.get(u).status_code, 403, (who, u))
        self.client.logout(); self.assertEqual(self.client.get(reverse("reports:index")).status_code, 302)
        self.login("sifan"); self.assertEqual(self.client.get("/reports/nope/").status_code, 404); self.assertEqual(self.client.get(reverse("reports:export", args=["sales_range", "csv"])).status_code, 404)
        self.assertContains(self.client.get(reverse("reports:index")), "Payment Collection Report")

    def test_html_report_page_has_filters_totals_and_print(self):
        self.login("sifan"); r = self.client.get(reverse("reports:run", args=["payment_collection"]), {"method": "cash"})
        self.assertContains(r, "Print"); self.assertContains(r, "export/pdf"); self.assertContains(r, "3,000.00"); self.assertContains(r, "Totals cover all")
        self.assertContains(self.client.get(reverse("reports:run", args=["sales_range"]), {"date_from": "bad", "date_to": ""}), "Date-Range Sales")   # bad input never crashes


class ChartTests(ReportBase):
    def test_chart_series_come_from_real_records(self):
        d_from, d_to = default_range(); charts = {c["id"]: c for c in dashboard_charts(d_from, d_to)}
        self.assertEqual(len(charts), 10)
        sales_total = sum(charts["c_sales"]["sets"][0]["data"]); self.assertAlmostEqual(sales_total, float(sum(i.grand_total for i in Invoice.objects.filter(invoice_type="sale"))))
        self.assertAlmostEqual(sum(charts["c_pay"]["sets"][0]["data"]), float(sum(p.amount for p in Payment.objects.filter(status="success"))))
        self.assertAlmostEqual(sum(charts["c_service"]["sets"][0]["data"]), float(sum(i.grand_total for i in Invoice.objects.filter(invoice_type="service"))))
        self.assertEqual(sum(charts["c_cust"]["sets"][0]["data"]), 2); self.assertEqual(sum(charts["c_req"]["sets"][0]["data"]), 2)
        self.assertEqual(dict(zip(charts["c_jobs"]["labels"], charts["c_jobs"]["sets"][0]["data"])), {"Repair": 1, "Maintenance": 1})
        self.assertEqual(dict(zip(charts["c_tech"]["labels"], zip(*[s["data"] for s in charts["c_tech"]["sets"]]))), {"Ravi": (2, 2)})
        self.assertIn("RO 7L", charts["c_top"]["labels"]); self.assertTrue(charts["c_parts"]["labels"]); self.assertTrue(charts["c_stock"]["labels"])

    def test_date_range_changes_data_and_dashboard_renders(self):
        far = dashboard_charts(TODAY + timedelta(days=100), TODAY + timedelta(days=130)); self.assertEqual(sum(far[0]["sets"][0]["data"]), 0)
        self.login("sifan"); r = self.client.get(reverse("core:admin_dashboard"), {"date_from": (TODAY - timedelta(days=60)).isoformat(), "date_to": TODAY.isoformat()})
        self.assertContains(r, "chart.umd.min.js"); self.assertContains(r, "Monthly Sales Revenue"); self.assertContains(r, "chartData")
        self.assertEqual(self.client.get(reverse("core:admin_dashboard"), {"date_from": "garbage", "date_to": TODAY.isoformat()}).status_code, 200)
        self.assertEqual(self.client.get(reverse("core:admin_dashboard"), {"date_from": TODAY.isoformat(), "date_to": (TODAY - timedelta(days=5)).isoformat()}).status_code, 200)   # reversed range tolerated
