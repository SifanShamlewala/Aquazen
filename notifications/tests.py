from datetime import timedelta
from unittest import mock

from django.core import mail
from django.urls import reverse
from django.utils import timezone

from core.testing import PW, AquaBase
from notifications.email_templates import DEFAULTS, render_email
from notifications.models import EmailDeliveryLog, EmailTemplate, Notification
from notifications.services import notify, send_email


class TemplateTests(AquaBase):
    def test_defaults_render_and_unknown_placeholders_are_safe(self):
        for key in DEFAULTS:
            s, b = render_email(key, name="Anita", title="T", message="M", otp="123456", minutes=10)
            self.assertTrue(s and b, key)
        EmailTemplate.objects.create(key="general", subject="{title} {nope}", body="Hi {name} {unknown}")
        self.assertEqual(render_email("general", name="A", title="X"), ("X {nope}", "Hi A {unknown}"))

    def test_customised_template_is_used_for_real_emails(self):
        EmailTemplate.objects.create(key="payment", subject="Receipt for you: {title}", body="Dear {name}, {message} -- from {business}")
        notify(self.cuser, "Payment successful", "We got 100", notif_type="payment", email=True)
        m = mail.outbox[-1]; self.assertEqual(m.subject, "Receipt for you: Payment successful"); self.assertIn("Dear Cust One, We got 100 -- from Aquazen", m.body)
        notify(self.cuser, "Something", "other", notif_type="info"); self.assertTrue(mail.outbox[-1].body.startswith("Hello Cust One"))       # other types keep defaults

    def test_otp_and_registration_use_templates(self):
        self.client.post(reverse("accounts:forgot_password"), {"email": "cust1@x.com"})
        self.assertRegex(mail.outbox[-1].body, r"OTP is: \d{6}")
        EmailTemplate.objects.create(key="otp", subject="Code", body="Your code {otp} (valid {minutes} min)")
        from django.core.cache import cache
        cache.clear(); EmailDeliveryLog.objects.all().delete()
        from accounts.models import PasswordResetOTP
        PasswordResetOTP.objects.all().delete()
        self.client.post(reverse("accounts:forgot_password"), {"email": "cust1@x.com"}); self.assertRegex(mail.outbox[-1].body, r"Your code \d{6} \(valid 10 min\)")
        reg = {"full_name": "New", "email": "new@x.com", "mobile": "9111111111", "address": "A", "city": "B", "state": "C", "pincode": "560001", "password": "abcdef1234", "confirm_password": "abcdef1234"}
        self.client.logout(); self.client.post(reverse("accounts:register"), reg)
        welcome = [m for m in mail.outbox if m.to == ["new@x.com"]][0]; self.assertIn("Hello New", welcome.body); self.assertIn("customer account has been created", welcome.body)


class ManagementTests(AquaBase):
    def test_pages_and_rbac(self):
        urls = [reverse("notifications:manage"), reverse("notifications:email_log"), reverse("notifications:templates"), reverse("notifications:template_edit", args=["payment"])]
        for who in ("cust1", "tech1"):
            self.client.logout(); self.login(who)
            for u in urls:
                self.assertEqual(self.client.get(u).status_code, 403, (who, u))
            self.assertEqual(self.client.post(reverse("notifications:email_retry_due")).status_code, 403); self.assertEqual(self.client.post(reverse("notifications:template_reset", args=["payment"])).status_code, 403)
        self.client.logout(); self.login("sifan")
        for u in urls:
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertEqual(self.client.get(reverse("notifications:template_edit", args=["bogus"])).status_code, 404)

    def test_manage_lists_everyones_notifications_with_filters(self):
        notify(self.cuser, "Hello cust", "m1", notif_type="payment", email=False); notify(self.tech, "Hello tech", "m2", notif_type="job", email=False)
        self.login("sifan"); r = self.client.get(reverse("notifications:manage"))
        self.assertContains(r, "Hello cust"); self.assertContains(r, "Hello tech")
        r = self.client.get(reverse("notifications:manage"), {"type": "job", "role": "technician", "q": "tech"}); self.assertContains(r, "Hello tech"); self.assertNotContains(r, "Hello cust")
        self.assertEqual(self.client.get(reverse("notifications:manage"), {"delivery": "failed", "read": "0", "sort": "type"}).status_code, 200)

    def test_template_edit_validation_reset_and_audit(self):
        self.login("sifan"); url = reverse("notifications:template_edit", args=["invoice"])
        self.assertContains(self.client.post(url, {"subject": "", "body": "x"}), "Subject is required"); self.assertContains(self.client.post(url, {"subject": "s", "body": " "}), "body is required")
        self.assertContains(self.client.post(reverse("notifications:template_edit", args=["otp"]), {"subject": "s", "body": "no code here"}), "{otp}")
        self.client.post(url, {"subject": "Inv {title}", "body": "Hello {name}\n{message}"}); self.assertEqual(EmailTemplate.objects.get(key="invoice").subject, "Inv {title}")
        self.assertContains(self.client.get(url), "Inv Upcoming filter replacement"); self.assertContains(self.client.get(reverse("notifications:templates")), "Customised")
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(action="email_template_updated").exists())
        self.client.post(reverse("notifications:template_reset", args=["invoice"])); self.assertFalse(EmailTemplate.objects.filter(key="invoice").exists())

    def test_manual_email_retry(self):
        with mock.patch("notifications.services.EmailMessage.send", side_effect=OSError("smtp down")):
            e = send_email("a@x.com", "Subject", "Body")
        self.assertEqual(e.status, "failed"); self.login("sifan")
        self.assertContains(self.client.get(reverse("notifications:email_log")), "smtp down")
        self.client.post(reverse("notifications:email_retry", args=[e.pk])); e.refresh_from_db(); self.assertEqual((e.status, e.attempts), ("sent", 2))
        with mock.patch("notifications.services.EmailMessage.send", side_effect=OSError("still down")):
            e2 = send_email("b@x.com", "S", "B")
        EmailDeliveryLog.objects.filter(pk=e2.pk).update(next_retry_at=timezone.now() - timedelta(minutes=1))
        self.client.post(reverse("notifications:email_retry_due")); e2.refresh_from_db(); self.assertEqual(e2.status, "sent")
        otp = send_email("c@x.com", "OTP", "123456", sensitive=True); self.assertEqual(otp.body, "")                                                   # OTP mails never stored
