import re
from datetime import timedelta

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PasswordResetOTP, Role, User
from accounts.services import create_user
from audit.models import AuditLog
from audit import services as audit
from core.numbering import next_number
from notifications.models import Notification

PW = "project123"


class Base(TestCase):
    def setUp(self):
        self.owner = create_user(username="sifan", email="sifan@x.com", password=PW, role_code="owner", full_name="Sifan", mobile="9000000001")
        self.tech = create_user(username="tech1", email="t1@x.com", password=PW, role_code="technician", full_name="Tech One", mobile="9000000002")
        self.cust = create_user(username="c1@x.com", email="c1@x.com", password=PW, role_code="customer", full_name="Cust One", mobile="9000000003")
        self.cust2 = create_user(username="c2@x.com", email="c2@x.com", password=PW, role_code="customer", full_name="Cust Two", mobile="9000000004")

    def login(self, u, pw=PW):
        return self.client.post(reverse("accounts:login"), {"identifier": u, "password": pw})


class AuthTests(Base):
    def test_role_redirects(self):
        for u, name in (("sifan", "core:admin_dashboard"), ("tech1", "core:technician_dashboard"), ("c1@x.com", "core:customer_dashboard")):
            self.client.logout()
            self.assertRedirects(self.login(u), reverse(name))

    def test_login_by_email_and_mobile(self):
        self.assertEqual(self.login("t1@x.com").status_code, 302)
        self.client.logout()
        self.assertEqual(self.login("9000000002").status_code, 302)

    def test_invalid_login_and_lockout(self):
        for _ in range(5):
            r = self.login("tech1", "wrongpass1")
            self.assertContains(r, "Invalid credentials")
        r = self.login("tech1", PW)
        self.assertContains(r, "locked")
        self.assertTrue(AuditLog.objects.filter(action="login_failed").exists())

    def test_inactive_user_blocked(self):
        self.tech.is_active = False
        self.tech.save()
        self.assertContains(self.login("tech1"), "deactivated")

    def test_registration_and_duplicates(self):
        data = {"full_name": "New Cust", "email": "new@x.com", "mobile": "9111111111", "address": "A", "city": "B", "state": "C",
                "pincode": "560001", "password": "abcdef1234", "confirm_password": "abcdef1234"}
        r = self.client.post(reverse("accounts:register"), data)
        self.assertRedirects(r, reverse("accounts:login"))
        u = User.objects.get(email="new@x.com")
        self.assertEqual(u.role_code, "customer")
        self.assertTrue(Notification.objects.filter(user=u, title__startswith="Welcome").exists())
        self.assertTrue(Notification.objects.filter(user=self.owner, notif_type="registration").exists())
        r = self.client.post(reverse("accounts:register"), {**data, "email": "NEW@x.com", "mobile": "9222222222"})
        self.assertContains(r, "already registered")
        r = self.client.post(reverse("accounts:register"), {**data, "email": "n2@x.com"})
        self.assertContains(r, "mobile number is already")

    def test_password_rules(self):
        base = {"full_name": "N", "email": "n3@x.com", "mobile": "9333333333", "address": "A", "city": "B", "state": "C", "pincode": "560001"}
        for pw in ("short1", "onlyletters", "123456789"):
            r = self.client.post(reverse("accounts:register"), {**base, "password": pw, "confirm_password": pw})
            self.assertContains(r, "Password must")
        r = self.client.post(reverse("accounts:register"), {**base, "password": "abcdef1234", "confirm_password": "different1"})
        self.assertContains(r, "do not match")

    def test_logout_requires_post(self):
        self.login("sifan")
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(self.client.get(reverse("core:admin_dashboard")).status_code, 302)


class OTPTests(Base):
    def _otp(self):
        m = mail.outbox[-1]
        return re.search(r"OTP is: (\d{6})", m.body).group(1)

    def test_full_flow(self):
        self.client.post(reverse("accounts:forgot_password"), {"email": "t1@x.com"})
        otp = self._otp()
        self.assertFalse(PasswordResetOTP.objects.filter(otp_hash=otp).exists())  # stored hashed
        r = self.client.post(reverse("accounts:verify_otp"), {"otp": otp})
        self.assertRedirects(r, reverse("accounts:reset_password"))
        r = self.client.post(reverse("accounts:reset_password"), {"password": "newpass1234", "confirm_password": "newpass1234"})
        self.assertRedirects(r, reverse("accounts:login"))
        self.assertEqual(self.login("tech1", "newpass1234").status_code, 302)

    def test_wrong_otp_attempt_limit(self):
        self.client.post(reverse("accounts:forgot_password"), {"email": "t1@x.com"})
        otp = self._otp()
        bad = "000000" if otp != "000000" else "111111"
        for _ in range(4):
            self.assertContains(self.client.post(reverse("accounts:verify_otp"), {"otp": bad}), "Incorrect OTP")
        self.assertContains(self.client.post(reverse("accounts:verify_otp"), {"otp": bad}), "Too many")
        self.assertContains(self.client.post(reverse("accounts:verify_otp"), {"otp": otp}), "No active OTP")

    def test_expired_otp(self):
        self.client.post(reverse("accounts:forgot_password"), {"email": "t1@x.com"})
        otp = self._otp()
        PasswordResetOTP.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.client.post(reverse("accounts:verify_otp"), {"otp": otp}), "expired")

    def test_unknown_email_no_enumeration_and_reset_needs_verification(self):
        r = self.client.post(reverse("accounts:forgot_password"), {"email": "nobody@x.com"})
        self.assertRedirects(r, reverse("accounts:verify_otp"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertRedirects(self.client.get(reverse("accounts:reset_password")), reverse("accounts:forgot_password"))

    def test_otp_not_logged_in_email_log(self):
        from notifications.models import EmailDeliveryLog
        self.client.post(reverse("accounts:forgot_password"), {"email": "t1@x.com"})
        self.assertEqual(EmailDeliveryLog.objects.get().body, "")

    def test_resend_cooldown(self):
        self.client.post(reverse("accounts:forgot_password"), {"email": "t1@x.com"})
        self.client.post(reverse("accounts:resend_otp"))
        self.assertEqual(len(mail.outbox), 1)


class RBACTests(Base):
    def test_anonymous_redirected(self):
        for n in ("core:admin_dashboard", "accounts:user_list", "audit:list", "core:settings", "notifications:list"):
            self.assertEqual(self.client.get(reverse(n)).status_code, 302)

    def test_forbidden_cross_role(self):
        self.login("tech1")
        for n in ("core:admin_dashboard", "core:customer_dashboard", "accounts:user_list", "audit:list", "core:settings"):
            self.assertEqual(self.client.get(reverse(n)).status_code, 403, n)
        self.assertEqual(self.client.post(reverse("accounts:user_toggle", args=[self.cust.pk])).status_code, 403)

    def test_customer_cannot_access_admin_or_tech(self):
        self.login("c1@x.com")
        self.assertEqual(self.client.get(reverse("core:technician_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:user_detail", args=[self.owner.pk])).status_code, 403)

    def test_notifications_only_own(self):
        n = Notification.objects.create(user=self.cust2, title="x", message="y")
        self.login("c1@x.com")
        self.assertEqual(self.client.post(reverse("notifications:mark_read", args=[n.pk])).status_code, 404)


class UserManagementTests(Base):
    def test_create_technician_gets_code(self):
        self.login("sifan")
        r = self.client.post(reverse("accounts:user_create"), {"full_name": "T Two", "username": "tech2", "email": "t2@x.com", "mobile": "9444444444",
                             "role": "technician", "password": "techpass123", "confirm_password": "techpass123"})
        u = User.objects.get(username="tech2")
        self.assertRedirects(r, reverse("accounts:user_detail", args=[u.pk]))
        self.assertRegex(u.profile.employee_code, r"^TEC-\d{4}-\d{4}$")

    def test_toggle_rules(self):
        self.login("sifan")
        self.client.post(reverse("accounts:user_toggle", args=[self.owner.pk]))
        self.owner.refresh_from_db(); self.assertTrue(self.owner.is_active)
        self.client.post(reverse("accounts:user_toggle", args=[self.tech.pk]))
        self.tech.refresh_from_db(); self.assertFalse(self.tech.is_active)

    def test_list_search_filter_sort(self):
        self.login("sifan")
        r = self.client.get(reverse("accounts:user_list"), {"q": "Tech", "role": "technician", "sort": "name", "dir": "desc"})
        self.assertContains(r, "tech1"); self.assertNotContains(r, "c2@x.com")


class CoreTests(Base):
    def test_numbering_format_and_uniqueness(self):
        a, b = next_number("sale"), next_number("sale")
        self.assertRegex(a, r"^SAL-\d{4}-0001$"); self.assertRegex(b, r"^SAL-\d{4}-0002$")
        self.assertEqual(next_number("product"), "PRD-0001")
        self.assertEqual(next_number("ro_unit"), "AQU-UNIT-0001")

    def test_audit_immutable(self):
        e = audit.log("t", "a", record_ref="1", updated={"password": "secret", "x": 1})
        self.assertEqual(e.updated_values["password"], "***")
        with self.assertRaises(PermissionError): e.save()
        with self.assertRaises(PermissionError): e.delete()
        with self.assertRaises(PermissionError): AuditLog.objects.all().update(action="z")
        with self.assertRaises(PermissionError): AuditLog.objects.all().delete()

    def test_notification_dedupe(self):
        from notifications.services import notify
        self.assertIsNotNone(notify(self.cust, "t", "m", dedupe_key="k1", email=False))
        self.assertIsNone(notify(self.cust, "t", "m", dedupe_key="k1", email=False))

    def test_email_failure_logged_and_retried(self):
        from notifications.models import EmailDeliveryLog
        from notifications.services import send_email, retry_failed_emails
        from unittest import mock
        with mock.patch("notifications.services.EmailMessage.send", side_effect=OSError("smtp down")):
            e = send_email("a@x.com", "s", "b")
        self.assertEqual(e.status, "failed")
        EmailDeliveryLog.objects.update(next_retry_at=timezone.now() - timedelta(minutes=1))
        tried, ok = retry_failed_emails()
        self.assertEqual((tried, ok), (1, 1))

    def test_settings_page_and_profile(self):
        self.login("sifan")
        self.assertEqual(self.client.get(reverse("core:settings")).status_code, 200)
        r = self.client.post(reverse("accounts:profile"), {"full_name": "Sifan X", "email": "other@x.com", "mobile": "9000000001"})
        self.assertContains(r, "current password")
        r = self.client.post(reverse("accounts:profile"), {"full_name": "Sifan X", "email": "sifan@x.com", "mobile": "9000000001"})
        self.assertRedirects(r, reverse("accounts:profile"))

    def test_pages_render(self):
        self.login("sifan")
        for n in ("core:admin_dashboard", "accounts:user_list", "accounts:user_create", "audit:list", "notifications:list", "accounts:profile", "accounts:change_password"):
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
