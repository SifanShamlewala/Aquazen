"""Security review as executable tests (PDF §30, §33.7)."""
import re

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import get_resolver, reverse

from accounts.models import User
from audit.models import AuditLog
from core.testing import PW, TODAY, AquaBase
from core.tests_demo import walk
from notifications.models import EmailDeliveryLog, Notification

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PUBLIC = {"/", "/about/", "/services/", "/how-it-works/", "/contact/", "/accounts/login/", "/accounts/register/", "/accounts/forgot-password/",
          "/accounts/verify-otp/", "/accounts/resend-otp/", "/accounts/reset-password/"}
COMMON = ("/accounts/profile/", "/accounts/change-password/", "/accounts/logout/", "/notifications/1/read/", "/notifications/read-all/")
CUSTOMER_OK = ("/portal/", "/app/customer/", "/notifications/", "/billing/invoices/1/pdf/", "/billing/invoices/1/print/", "/billing/invoices/1/pay-now/", "/billing/payments/1/result/",
               "/billing/payments/1/receipt/", "/service/photo/", "/service/reports/") + COMMON
TECH_OK = ("/service/my/", "/app/technician/", "/notifications/", "/service/photo/", "/service/reports/") + COMMON


def role_allowed(path, role):
    if path in PUBLIC:
        return True
    if path.startswith(("/notifications/manage", "/notifications/email-log", "/notifications/templates")):
        return False
    return any(path.startswith(p) for p in (CUSTOMER_OK if role == "customer" else TECH_OK))


class AccessMatrixTests(AquaBase):
    def routes(self):
        skip = ("/static/", "/media/")
        out = [(p, n) for p, n in walk(get_resolver().url_patterns) if not p.startswith(skip)]
        self.assertGreater(len(out), 150)
        return out

    def test_anonymous_can_only_reach_public_pages(self):
        for path, name in self.routes():
            r = self.client.get(path)
            self.assertLess(r.status_code, 500, path)
            if path not in PUBLIC:
                self.assertNotEqual(r.status_code, 200, f"anonymous reached {path}")

    def test_customer_and_technician_cannot_reach_other_roles_screens(self):
        for who, role in (("cust1", "customer"), ("tech1", "technician")):
            self.client.logout(); self.login(who)
            for path, name in self.routes():
                if path == "/accounts/logout/":
                    continue
                r = self.client.get(path)
                self.assertLess(r.status_code, 500, (who, path))
                if not role_allowed(path, role):
                    self.assertIn(r.status_code, (302, 403, 404, 405), f"{who} got {r.status_code} on {path}")
                    self.assertNotEqual(r.status_code, 200, f"{who} reached {path}")

    def test_owner_pages_never_crash(self):
        self.login("sifan")
        for path, name in self.routes():
            if path != "/accounts/logout/":
                self.assertLess(self.client.get(path).status_code, 500, path)

    def test_state_changing_routes_reject_get(self):
        self.login("sifan")
        for path, name in self.routes():
            if re.search(r"/(toggle|confirm|cancel|resolve|retry|void|reset|pay|credit|run-reminders|verify|transfer|status|action|read-all|logout|review|assign|submit|resend-otp)/$", path) and "pay-now" not in path:
                self.assertIn(self.client.get(path).status_code, (302, 404, 405, 403), path)   # never performs the action on GET


class CsrfTests(AquaBase):
    def test_posts_without_token_are_rejected(self):
        c = Client(enforce_csrf_checks=True)
        for url, data in ((reverse("accounts:login"), {"identifier": "sifan", "password": PW}), (reverse("accounts:register"), {}), (reverse("accounts:forgot_password"), {"email": "a@b.co"}),
                          (reverse("contact"), {"name": "x"}), (reverse("accounts:logout"), {})):
            self.assertEqual(c.post(url, data).status_code, 403, url)

    def test_authenticated_state_changes_need_a_token(self):
        c = Client(enforce_csrf_checks=True)
        page = c.get(reverse("accounts:login")); token = page.cookies["csrftoken"].value
        r = c.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW, "csrfmiddlewaretoken": token}); self.assertEqual(r.status_code, 302)
        for url in (reverse("accounts:user_toggle", args=[self.tech.pk]), reverse("masters:brand_create"), reverse("customers:customer_toggle", args=[self.cust.pk]),
                    reverse("billing:invoice_credit", args=[1]), reverse("maintenance:run_reminders"), reverse("notifications:email_retry_due")):
            self.assertEqual(c.post(url, {}).status_code, 403, url)
        self.tech.refresh_from_db(); self.assertTrue(self.tech.is_active)
        token = c.cookies["csrftoken"].value
        self.assertEqual(c.post(reverse("accounts:user_toggle", args=[self.tech.pk]), {"csrfmiddlewaretoken": token}).status_code, 302)
        self.tech.refresh_from_db(); self.assertFalse(self.tech.is_active)

    def test_all_post_forms_in_templates_carry_a_token(self):
        import pathlib
        bad = []
        for f in pathlib.Path(settings.BASE_DIR, "templates").rglob("*.html"):
            txt = f.read_text()
            for m in re.finditer(r"<form\b([^>]*)>(.*?)</form>", txt, re.S):
                if 'method="post"' in m.group(1).lower() and "csrf_token" not in m.group(2):
                    bad.append(str(f.relative_to(settings.BASE_DIR)))
        self.assertEqual(bad, [])


class InputAttackTests(AquaBase):
    def test_xss_is_escaped_everywhere(self):
        evil = '<script>alert("x")</script>'
        reg = {"full_name": evil, "email": "evil@x.com", "mobile": "9111111111", "address": evil, "city": "B", "state": "C", "pincode": "560001", "password": "abcdef1234", "confirm_password": "abcdef1234"}
        self.client.post(reverse("accounts:register"), reg)
        from customers.models import Customer
        c = Customer.objects.get(email="evil@x.com")
        self.login("sifan")
        for url in (reverse("customers:customer_list"), reverse("customers:customer_detail", args=[c.pk]), reverse("accounts:user_list"), reverse("core:search") + "?q=evil", reverse("audit:list"), reverse("notifications:manage")):
            body = self.client.get(url).content.decode()
            self.assertNotIn(evil, body, url)
        self.client.logout(); self.client.post(reverse("accounts:login"), {"identifier": "evil@x.com", "password": "abcdef1234"})
        self.assertNotIn(evil, self.client.get(reverse("core:customer_dashboard")).content.decode())

    def test_sql_injection_and_bad_sort_params_are_harmless(self):
        self.login("sifan"); before = User.objects.count()
        for url in (reverse("accounts:user_list"), reverse("customers:customer_list"), reverse("masters:product_list"), reverse("inventory:ledger"), reverse("billing:invoice_list")):
            r = self.client.get(url, {"q": "' OR '1'='1'; DROP TABLE accounts_user;--", "sort": "pk; DROP TABLE x", "dir": "desc;--", "page": "abc", "status": "1 OR 1=1", "date_from": "'; --"})
            self.assertEqual(r.status_code, 200, url)
        self.assertEqual(User.objects.count(), before)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounts:login")).status_code, 200)
        r = self.client.post(reverse("accounts:login"), {"identifier": "' OR 1=1 --", "password": "x"}); self.assertEqual(r.status_code, 200)

    def test_open_redirect_blocked(self):
        for nxt in ("https://evil.example/", "//evil.example/x", "javascript:alert(1)"):
            self.client.logout()
            r = self.client.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW, "next": nxt}); self.assertEqual(r.status_code, 302)
            self.assertNotIn("evil", r["Location"]); self.assertTrue(r["Location"].startswith("/app/"))
        self.client.logout(); r = self.client.post(reverse("accounts:login"), {"identifier": "sifan", "password": PW, "next": "/customers/"}); self.assertEqual(r["Location"], "/customers/")

    def test_role_cannot_be_escalated_through_forms(self):
        self.login("cust1")
        self.client.post(reverse("accounts:profile"), {"full_name": "Cust One", "email": "cust1@x.com", "mobile": "9000000003", "role": "owner", "is_staff": "on", "is_superuser": "on", "is_active": "on"})
        u = User.objects.get(username="cust1"); self.assertEqual((u.role_code, u.is_staff, u.is_superuser), ("customer", False, False))
        self.assertEqual(self.client.post(reverse("accounts:user_create"), {"username": "x", "role": "owner"}).status_code, 403)

    def test_deactivated_user_session_stops_working(self):
        self.login("cust1"); self.assertEqual(self.client.get(reverse("core:customer_dashboard")).status_code, 200)
        User.objects.filter(username="cust1").update(is_active=False)
        self.assertEqual(self.client.get(reverse("core:customer_dashboard")).status_code, 302)


class FileAndSecretTests(AquaBase):
    def test_private_files_are_not_web_reachable_and_names_are_random(self):
        from service import services as svc
        self.login("sifan"); u = self.unit()
        req = svc.create_request(customer=self.cust, ro_unit=u, request_type="inspection", description="x", user=self.owner)
        img = svc.add_image(file=SimpleUploadedFile("shell.php.png", PNG, content_type="image/png"), kind="problem", user=self.owner, service_request=req)
        self.assertTrue(img.file.name.startswith("service/") and img.file.name.endswith(".png")); self.assertNotIn("shell", img.file.name)
        self.assertFalse(str(settings.PRIVATE_ROOT).startswith(str(settings.MEDIA_ROOT)))
        for url in ("/media/" + img.file.name, "/private_media/" + img.file.name, "/static/" + img.file.name):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.get(reverse("service:photo", args=[img.pk])).status_code, 200)

    def test_no_secrets_in_audit_notifications_or_email_logs(self):
        self.login("cust1")
        self.client.post(reverse("accounts:change_password"), {"current_password": PW, "new_password": "BrandNew98765", "confirm_password": "BrandNew98765"})
        self.client.logout(); self.client.post(reverse("accounts:login"), {"identifier": "tech1", "password": "wrong-password-1"})
        self.client.post(reverse("accounts:forgot_password"), {"email": "cust1@x.com"})
        blob = " ".join(str(a.updated_values) + str(a.previous_values) + a.remarks + a.record_ref for a in AuditLog.objects.all())
        for secret in (PW, "BrandNew98765", "wrong-password-1"):
            self.assertNotIn(secret, blob)
        mail_blob = " ".join(e.body + e.subject for e in EmailDeliveryLog.objects.all()) + " ".join(n.message for n in Notification.objects.all())
        self.assertNotRegex(mail_blob, r"OTP is: \d{6}"); self.assertTrue(EmailDeliveryLog.objects.filter(subject__icontains="OTP", body="").exists())
        u = User.objects.get(username="cust1"); self.assertNotIn("BrandNew98765", u.password); self.assertIn("$", u.password)

    def test_settings_hardening(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY); self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax"); self.assertEqual(settings.X_FRAME_OPTIONS, "DENY")
        self.assertTrue(settings.SECURE_CONTENT_TYPE_NOSNIFF); self.assertNotIn("django.contrib.admin", settings.INSTALLED_APPS)
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        r = self.client.get("/definitely-not-here/"); self.assertEqual(r.status_code, 404); self.assertContains(r, "Page not found", status_code=404); self.assertNotContains(r, "Traceback", status_code=404)
        self.assertEqual(self.client.get(reverse("home"))["X-Frame-Options"], "DENY"); self.assertEqual(self.client.get(reverse("home"))["X-Content-Type-Options"], "nosniff")
        self.assertTrue(settings.SECRET_KEY)
        self.assertFalse(getattr(settings, "DEBUG_PROPAGATE_EXCEPTIONS", False))

    def test_gateway_never_asks_for_card_data(self):
        from billing import services as b
        inv = b.create_issued_invoice(invoice_type="sale", customer=self.cust, invoice_date=TODAY, lines=[{"description": "x", "quantity": 1, "unit_price": 100, "tax_rate": 0}])
        self.login("cust1"); page = self.client.get(reverse("billing:pay_now", args=[inv.pk])).content.decode().lower()
        for field in ("card number", "cvv", "expiry", "card_number", "name=\"card", "type=\"password\"", "account number", "otp"):
            self.assertNotIn(field, page)
        self.assertIn("simulation", page)
