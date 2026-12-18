import json
import os
import urllib.error
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.core import mail
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.fees import services as fee_services
from apps.fees.models import FeeHead, FeeStructure, Invoice
from apps.students import services as student_services
from apps.students.models import StudentGuardian
from apps.tenants.models import AcademicSession
from integrations import sms
from integrations.base import NotConfigured
from integrations.sms import SMSSendError

from . import services
from .models import Announcement, MessageLog, Notification

PW = erp_testkit.PW
make_student = erp_testkit.make_student

SMS_KEYS = [
    "SMS_PROVIDER", "SMS_HTTP_URL", "SMS_HTTP_METHOD", "SMS_HTTP_PARAMS",
    "SMS_HTTP_HEADERS", "SMS_HTTP_BODY", "SMS_HTTP_TO_FORMAT", "SMS_HTTP_SUCCESS_TEXT",
]


def sms_env(**values):
    env = {key: "" for key in SMS_KEYS}
    env.update(values)
    return mock.patch.dict(os.environ, env)


def http_env(**extra):
    env = {
        "SMS_PROVIDER": "http",
        "SMS_HTTP_URL": "https://sms.example.test/send",
        "SMS_HTTP_PARAMS": json.dumps({"key": "K", "to": "{to}", "text": "{message}"}),
    }
    env.update(extra)
    return env


class FakeResponse:
    def __init__(self, status=200, body=b"OK"):
        self.status = status
        self._body = body

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def build_gateway(**extra):
    with sms_env(**http_env(**extra)):
        return sms.get_gateway()


class SMSGatewayConfigTests(SimpleTestCase):
    def test_empty_provider_not_configured(self):
        with sms_env():
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_unknown_provider_not_configured(self):
        with sms_env(SMS_PROVIDER="acme"):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_missing_url(self):
        with sms_env(SMS_PROVIDER="http"):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_bad_scheme(self):
        with sms_env(**http_env(SMS_HTTP_URL="ftp://sms.example.test/send")):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_missing_placeholders(self):
        with sms_env(**http_env(SMS_HTTP_PARAMS=json.dumps({"key": "K", "to": "{to}"}))):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_invalid_json(self):
        with sms_env(**http_env(SMS_HTTP_PARAMS="{not json")):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_json_must_be_object(self):
        with sms_env(**http_env(SMS_HTTP_PARAMS="[1, 2]")):
            with self.assertRaises(NotConfigured):
                sms.get_gateway()

    def test_bad_method_and_formats(self):
        for key, value in (("SMS_HTTP_METHOD", "PUT"), ("SMS_HTTP_BODY", "xml"),
                           ("SMS_HTTP_TO_FORMAT", "weird")):
            with self.subTest(key=key):
                with sms_env(**http_env(**{key: value})):
                    with self.assertRaises(NotConfigured):
                        sms.get_gateway()

    def test_valid_config_builds_gateway(self):
        self.assertIsInstance(build_gateway(), sms.HTTPSMSGateway)


class SMSGatewaySendTests(SimpleTestCase):
    def send(self, gateway, to="9876543210", message="Hello & welcome", response=None, **kw):
        patcher = mock.patch(
            "integrations.sms.urllib.request.urlopen",
            return_value=response or FakeResponse(), **kw)
        with patcher as opened:
            gateway.send(to, message)
        return opened

    def test_get_builds_query(self):
        opened = self.send(build_gateway())
        request = opened.call_args[0][0]
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        query = parse_qs(urlsplit(request.full_url).query)
        self.assertEqual(query["to"], ["919876543210"])
        self.assertEqual(query["text"], ["Hello & welcome"])
        self.assertEqual(query["key"], ["K"])
        self.assertEqual(opened.call_args[1]["timeout"], 8)

    def test_post_form(self):
        opened = self.send(build_gateway(SMS_HTTP_METHOD="POST"))
        request = opened.call_args[0][0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/x-www-form-urlencoded")
        self.assertEqual(parse_qs(request.data.decode())["text"], ["Hello & welcome"])

    def test_post_json(self):
        opened = self.send(build_gateway(SMS_HTTP_METHOD="POST", SMS_HTTP_BODY="json"))
        request = opened.call_args[0][0]
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), {
            "key": "K", "to": "919876543210", "text": "Hello & welcome"})

    def test_custom_headers(self):
        opened = self.send(build_gateway(SMS_HTTP_HEADERS=json.dumps({"Authorization": "Bearer T"})))
        self.assertEqual(opened.call_args[0][0].get_header("Authorization"), "Bearer T")

    def test_placeholder_in_url_is_quoted(self):
        gateway = build_gateway(
            SMS_HTTP_URL="https://sms.example.test/send/{to}",
            SMS_HTTP_PARAMS=json.dumps({"text": "{message}"}))
        request = self.send(gateway).call_args[0][0]
        self.assertTrue(urlsplit(request.full_url).path.endswith("/919876543210"))

    def test_substitution_is_single_pass(self):
        request = self.send(build_gateway(), message="literal {to} stays").call_args[0][0]
        self.assertEqual(parse_qs(urlsplit(request.full_url).query)["text"], ["literal {to} stays"])

    def test_number_formats(self):
        self.assertEqual(build_gateway().format_number("+91 98765-43210"), "919876543210")
        self.assertEqual(build_gateway(SMS_HTTP_TO_FORMAT="e164").format_number("9876543210"), "+919876543210")
        self.assertEqual(build_gateway(SMS_HTTP_TO_FORMAT="national").format_number("+919876543210"), "9876543210")

    def test_non_2xx_status_rejected(self):
        with self.assertRaises(SMSSendError) as ctx:
            self.send(build_gateway(), response=FakeResponse(status=500))
        self.assertIn("500", str(ctx.exception))

    def test_http_error_hides_url(self):
        error = urllib.error.HTTPError("https://x.test/?key=SECRET", 503, "bad", {}, None)
        with mock.patch("integrations.sms.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(SMSSendError) as ctx:
                build_gateway().send("9876543210", "hi")
        self.assertIn("503", str(ctx.exception))
        self.assertNotIn("SECRET", str(ctx.exception))

    def test_network_error_hides_details(self):
        with mock.patch("integrations.sms.urllib.request.urlopen",
                        side_effect=urllib.error.URLError("secret host")):
            with self.assertRaises(SMSSendError) as ctx:
                build_gateway().send("9876543210", "hi")
        self.assertNotIn("secret", str(ctx.exception))

    def test_success_text_required_when_configured(self):
        gateway = build_gateway(SMS_HTTP_SUCCESS_TEXT="ACCEPTED")
        with self.assertRaises(SMSSendError):
            self.send(gateway, response=FakeResponse(body=b"ERROR 12"))
        self.send(gateway, response=FakeResponse(body=b"ACCEPTED id=1"))


class FakeGateway:
    def __init__(self, fail_for=()):
        self.sent = []
        self.fail_for = set(fail_for)

    def send(self, to, message):
        if to in self.fail_for:
            raise SMSSendError("Rejected by gateway.")
        self.sent.append((to, message))


class CommBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.session_b = AcademicSession.all_objects.get(school=cls.b)
        role = Role.all_objects.get(school=cls.a, code="accountant")
        cls.accountant = User.objects.create_user(
            "acc", "acc@example.com", PW, school=cls.a, role=role)
        cls.stu1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.stu2 = make_student(cls.a, cls.class2, cls.sec2, first="Ben", roll=1)
        cls.stu_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        link1 = student_services.add_guardian(
            cls.stu1, name="Guardian One", relation="mother",
            phone="9111111111", email="g1@example.com")
        cls.g1 = link1.guardian
        cls.parent1, _pw = student_services.create_guardian_login(cls.g1)
        link2 = student_services.add_guardian(
            cls.stu2, name="Guardian Two", relation="father", phone="9222222222")
        cls.g2 = link2.guardian
        student_services.add_guardian(
            cls.stu_b, name="Guardian B", relation="father",
            phone="9333333333", email="gb@example.com")

    def post_announce(self, channels=("send_inapp", "send_email"), **extra):
        data = {"title": "Holiday", "body": "School is closed tomorrow.",
                "audience": "parents_all", "school_class": ""}
        for channel in channels:
            data[channel] = "on"
        data.update(extra)
        return self.client.post(reverse("communication:announce"), data)


class AnnouncementTests(CommBase):
    def test_parents_all_inapp_and_email(self):
        self.client.force_login(self.admin_a)
        resp = self.post_announce()
        self.assertEqual(resp.status_code, 302)
        a = Announcement.all_objects.get(school=self.a)
        self.assertEqual((a.recipients_total, a.sent_count, a.failed_count, a.skipped_count), (2, 2, 0, 2))
        self.assertEqual(Notification.all_objects.filter(user=self.parent1).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["g1@example.com"])
        self.assertEqual(MessageLog.all_objects.filter(announcement=a).count(), 4)
        self.assertTrue(AuditLog.objects.filter(action="ANNOUNCEMENT_SENT").exists())

    def test_other_school_guardians_never_included(self):
        self.client.force_login(self.admin_a)
        self.post_announce()
        self.assertFalse(MessageLog.all_objects.filter(recipient_name="Guardian B").exists())
        self.assertEqual(Notification.all_objects.filter(school=self.b).count(), 0)

    def test_one_class_only(self):
        self.client.force_login(self.admin_a)
        self.post_announce(audience="parents_class", school_class=self.class1.pk)
        a = Announcement.all_objects.get(school=self.a)
        self.assertEqual(a.recipients_total, 1)
        self.assertEqual(a.school_class_id, self.class1.pk)

    def test_class_required_for_class_audience(self):
        self.client.force_login(self.admin_a)
        resp = self.post_announce(audience="parents_class", school_class="")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Announcement.all_objects.count(), 0)

    def test_other_school_class_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.post_announce(audience="parents_class", school_class=self.class_b.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Announcement.all_objects.count(), 0)

    def test_staff_audience(self):
        self.client.force_login(self.admin_a)
        self.post_announce(audience="staff_all", channels=("send_inapp",))
        a = Announcement.all_objects.get(school=self.a)
        self.assertEqual(a.recipients_total, 3)  # admin_a, teacher_a, acc
        self.assertEqual(Notification.all_objects.filter(user=self.teacher_a).count(), 1)
        self.assertEqual(Notification.all_objects.filter(user=self.parent1).count(), 0)

    def test_withdrawn_student_guardian_excluded(self):
        student_services.change_status(
            student=self.stu2, new_status="withdrawn", reason="Left", user=None)
        self.client.force_login(self.admin_a)
        self.post_announce()
        a = Announcement.all_objects.get(school=self.a)
        self.assertEqual((a.recipients_total, a.sent_count, a.skipped_count), (1, 2, 0))

    def test_inactive_login_is_skipped_for_inapp(self):
        User.objects.filter(pk=self.parent1.pk).update(is_active=False)
        self.client.force_login(self.admin_a)
        self.post_announce(channels=("send_inapp",))
        self.assertEqual(Notification.all_objects.count(), 0)
        self.assertEqual(Announcement.all_objects.get().skipped_count, 2)

    def test_no_channel_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.post_announce(channels=())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Announcement.all_objects.count(), 0)

    def test_no_recipients_rejected(self):
        AcademicSession.all_objects.filter(school=self.a).update(is_current=False)
        self.client.force_login(self.admin_a)
        resp = self.post_announce()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "no recipients")

    def test_recipient_limit(self):
        self.client.force_login(self.admin_a)
        with mock.patch("apps.communication.services.MAX_RECIPIENTS", 1):
            resp = self.post_announce()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Too many recipients")
        self.assertEqual(Announcement.all_objects.count(), 0)

    def test_multiline_title_rejected_by_service(self):
        with self.assertRaises(services.CommunicationError):
            services.send_announcement(
                school=self.a, user=self.admin_a, title="a\nb", body="x",
                audience="parents_all", school_class=None, channels=["inapp"])

    def test_unknown_channel_rejected_by_service(self):
        with self.assertRaises(services.CommunicationError):
            services.send_announcement(
                school=self.a, user=self.admin_a, title="t", body="x",
                audience="parents_all", school_class=None, channels=["pigeon"])


class DeliveryFailureTests(CommBase):
    def test_sms_not_configured_is_reported_and_nothing_stored(self):
        self.client.force_login(self.admin_a)
        with sms_env():
            resp = self.post_announce(channels=("send_sms",))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not configured")
        self.assertEqual(Announcement.all_objects.count(), 0)
        self.assertEqual(MessageLog.all_objects.count(), 0)

    def test_sms_sent_through_gateway(self):
        gateway = FakeGateway()
        self.client.force_login(self.admin_a)
        with mock.patch("integrations.sms.get_gateway", return_value=gateway):
            self.post_announce(channels=("send_sms",))
        self.assertEqual({to for to, _m in gateway.sent}, {"9111111111", "9222222222"})
        self.assertIn("Holiday: School is closed tomorrow.", gateway.sent[0][1])
        self.assertEqual(Announcement.all_objects.get().sent_count, 2)

    def test_sms_failure_is_logged_per_recipient(self):
        gateway = FakeGateway(fail_for={"9222222222"})
        self.client.force_login(self.admin_a)
        with mock.patch("integrations.sms.get_gateway", return_value=gateway):
            self.post_announce(channels=("send_sms",))
        a = Announcement.all_objects.get()
        self.assertEqual((a.sent_count, a.failed_count), (1, 1))
        failed = MessageLog.all_objects.get(status="failed")
        self.assertEqual(failed.recipient_name, "Guardian Two")

    def test_email_failure_is_logged_without_leaking_details(self):
        self.client.force_login(self.admin_a)
        with mock.patch("apps.communication.services.EmailMessage.send",
                        side_effect=OSError("smtp secret")):
            self.post_announce(channels=("send_email",))
        failed = MessageLog.all_objects.get(status="failed")
        self.assertEqual(failed.error, "Could not send email.")
        self.assertNotIn("secret", failed.error)

    def test_email_connection_failure(self):
        fake_connection = mock.MagicMock()
        fake_connection.open.side_effect = OSError("down")
        self.client.force_login(self.admin_a)
        with mock.patch("apps.communication.services.get_connection", return_value=fake_connection):
            self.post_announce(channels=("send_email",))
        failed = MessageLog.all_objects.get(status="failed")
        self.assertEqual(failed.error, "Email server unavailable.")


class PermissionAndScopeTests(CommBase):
    def test_announce_permissions(self):
        for user, expected in ((self.teacher_a, 403), (self.accountant, 403),
                               (self.parent1, 403), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("communication:announce")).status_code, expected)

    def test_log_permissions(self):
        for user, expected in ((self.teacher_a, 403), (self.parent1, 403),
                               (self.accountant, 200), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("communication:log")).status_code, expected)

    def test_anonymous_redirected(self):
        for name in ("inbox", "announce", "log", "fee_reminders", "announcements"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(f"communication:{name}")).status_code, 302)

    def test_lists_are_scoped(self):
        Announcement.all_objects.create(
            school=self.b, title="B-ONLY-TITLE", body="x", audience="staff_all", channels=["inapp"])
        MessageLog.all_objects.create(
            school=self.b, channel="sms", purpose="announcement", recipient_name="B-RECIP",
            body="b", status="sent")
        self.client.force_login(self.admin_a)
        self.assertNotContains(self.client.get(reverse("communication:announcements")), "B-ONLY-TITLE")
        self.assertNotContains(self.client.get(reverse("communication:log")), "B-RECIP")

    def test_log_filter(self):
        self.client.force_login(self.admin_a)
        self.post_announce()
        resp = self.client.get(reverse("communication:log"), {"status": "skipped"})
        self.assertContains(resp, "No email address.")
        self.assertNotContains(resp, "Could not send")

    def test_log_entries_are_immutable(self):
        entry = MessageLog.all_objects.create(
            school=self.a, channel="sms", purpose="announcement", recipient_name="x",
            body="b", status="sent")
        entry.status = "failed"
        with self.assertRaises(ValueError):
            entry.save()
        with self.assertRaises(ValueError):
            entry.delete()


class InboxTests(CommBase):
    def setUp(self):
        self.n_parent = Notification.all_objects.create(
            school=self.a, user=self.parent1, title="For parent", body="hello")
        self.n_admin = Notification.all_objects.create(
            school=self.a, user=self.admin_a, title="For admin", body="hi")

    def test_sees_only_own_notifications(self):
        self.client.force_login(self.parent1)
        resp = self.client.get(reverse("communication:inbox"))
        self.assertContains(resp, "For parent")
        self.assertNotContains(resp, "For admin")
        self.assertEqual(resp.context["unread_notifications"], 1)

    def test_mark_read(self):
        self.client.force_login(self.parent1)
        self.client.post(reverse("communication:mark_read", args=[self.n_parent.pk]))
        self.n_parent.refresh_from_db()
        self.assertIsNotNone(self.n_parent.read_at)

    def test_cannot_mark_others_notification(self):
        self.client.force_login(self.parent1)
        resp = self.client.post(reverse("communication:mark_read", args=[self.n_admin.pk]))
        self.assertEqual(resp.status_code, 404)
        self.n_admin.refresh_from_db()
        self.assertIsNone(self.n_admin.read_at)

    def test_mark_all_read_only_touches_own(self):
        self.client.force_login(self.parent1)
        self.client.post(reverse("communication:mark_all_read"))
        self.n_parent.refresh_from_db()
        self.n_admin.refresh_from_db()
        self.assertIsNotNone(self.n_parent.read_at)
        self.assertIsNone(self.n_admin.read_at)

    def test_announcement_reaches_parent_inbox(self):
        self.client.force_login(self.admin_a)
        self.post_announce(channels=("send_inapp",), title="Sports Day")
        self.client.force_login(self.parent1)
        self.assertContains(self.client.get(reverse("communication:inbox")), "Sports Day")

    def test_notification_user_must_match_school(self):
        with self.assertRaises(ValueError):
            Notification.all_objects.create(
                school=self.b, user=self.parent1, title="x", body="y")


class ReminderBase(CommBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tuition = FeeHead.all_objects.create(school=cls.a, name="Tuition")
        today = fee_services.local_today(cls.a)
        for school_class in (cls.class1, cls.class2):
            FeeStructure.all_objects.create(
                school=cls.a, session=cls.session_a, school_class=school_class,
                fee_head=cls.tuition, amount=Decimal("1000"))
            fee_services.generate_invoices(
                school=cls.a, session=cls.session_a, school_class=school_class,
                fee_heads=[cls.tuition], title="Term 1", due_date=today + timedelta(days=30))
        cls.inv1 = Invoice.all_objects.get(school=cls.a, student=cls.stu1)
        cls.inv2 = Invoice.all_objects.get(school=cls.a, student=cls.stu2)

    def overdue(self, *invoices, days=5):
        due = fee_services.local_today(self.a) - timedelta(days=days)
        Invoice.all_objects.filter(pk__in=[i.pk for i in invoices]).update(due_date=due)

    def run_reminders(self, channels=("email",)):
        return services.send_fee_reminders(
            school=self.a, user=self.admin_a, channels=list(channels))


class FeeReminderServiceTests(ReminderBase):
    def test_reminder_sent_with_details(self):
        self.overdue(self.inv1)
        result = self.run_reminders()
        self.assertEqual(result["invoices"], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["g1@example.com"])
        self.assertIn(self.inv1.invoice_no, mail.outbox[0].body)
        self.assertIn("1000.00", mail.outbox[0].body)
        log = MessageLog.all_objects.get(channel="email")
        self.assertEqual((log.purpose, log.ref), ("fee_reminder", f"invoice:{self.inv1.pk}"))

    def test_partial_payment_shows_remaining_balance(self):
        self.overdue(self.inv1)
        fee_services.record_payment(self.inv1, amount=Decimal("400"), method="cash")
        self.run_reminders()
        self.assertIn("600.00", mail.outbox[0].body)

    def test_not_overdue_paid_and_cancelled_excluded(self):
        # inv1 stays in the future, inv2 is overdue but paid
        self.overdue(self.inv2)
        fee_services.record_payment(self.inv2, amount=Decimal("1000"), method="cash")
        with self.assertRaises(services.CommunicationError):
            self.run_reminders()
        self.overdue(self.inv1)
        fee_services.cancel_invoice(self.inv1, reason="x")
        with self.assertRaises(services.CommunicationError):
            self.run_reminders()

    def test_cooldown_blocks_second_run_until_it_passes(self):
        self.overdue(self.inv1)
        self.run_reminders()
        with self.assertRaises(services.CommunicationError):
            self.run_reminders()
        MessageLog.all_objects.update(created_at=timezone.now() - timedelta(days=4))
        self.run_reminders()
        self.assertEqual(len(mail.outbox), 2)

    def test_failed_send_does_not_start_cooldown(self):
        self.overdue(self.inv1)
        with mock.patch("apps.communication.services.EmailMessage.send", side_effect=OSError("x")):
            result = self.run_reminders()
        self.assertEqual(result["counts"]["failed"], 1)
        self.run_reminders()
        self.assertEqual(len(mail.outbox), 1)

    def test_skipped_does_not_start_cooldown(self):
        self.overdue(self.inv2)  # guardian two has no email
        result = self.run_reminders()
        self.assertEqual(result["counts"]["skipped"], 1)
        again = self.run_reminders()
        self.assertEqual(again["counts"]["skipped"], 1)

    def test_invoice_without_guardian(self):
        self.overdue(self.inv1)
        StudentGuardian.all_objects.filter(student=self.stu1).delete()
        result = self.run_reminders()
        self.assertEqual((result["invoices"], result["no_guardian"]), (1, 1))
        self.assertEqual(MessageLog.all_objects.count(), 0)

    def test_batch_limit_spreads_over_runs(self):
        self.overdue(self.inv1, self.inv2)
        with mock.patch("apps.communication.services.MAX_REMINDER_INVOICES", 1):
            first = self.run_reminders()
            second = self.run_reminders()
        self.assertEqual((first["invoices"], second["invoices"]), (1, 1))
        refs = set(MessageLog.all_objects.values_list("ref", flat=True))
        self.assertEqual(refs, {f"invoice:{self.inv1.pk}", f"invoice:{self.inv2.pk}"})

    def test_sms_not_configured_blocks_run(self):
        self.overdue(self.inv1)
        with sms_env():
            with self.assertRaises(services.CommunicationError):
                self.run_reminders(channels=("sms",))
        self.assertEqual(MessageLog.all_objects.count(), 0)


class FeeReminderViewTests(ReminderBase):
    def test_accountant_lists_and_sends(self):
        self.overdue(self.inv1)
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("communication:fee_reminders"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r["invoice"].pk for r in resp.context["rows"]], [self.inv1.pk])
        resp = self.client.post(reverse("communication:fee_reminders"), {"send_email": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(AuditLog.objects.filter(action="FEE_REMINDERS_SENT").exists())
        resp = self.client.get(reverse("communication:fee_reminders"))
        self.assertTrue(resp.context["rows"][0]["recent"])

    def test_no_channel_sends_nothing(self):
        self.overdue(self.inv1)
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("communication:fee_reminders"), {})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(MessageLog.all_objects.count(), 0)

    def test_teacher_and_parent_forbidden(self):
        for user in (self.teacher_a, self.parent1):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("communication:fee_reminders")).status_code, 403)

    def test_other_school_invoices_not_listed(self):
        head_b = FeeHead.all_objects.create(school=self.b, name="Tuition")
        FeeStructure.all_objects.create(
            school=self.b, session=self.session_b, school_class=self.class_b,
            fee_head=head_b, amount=Decimal("500"))
        fee_services.generate_invoices(
            school=self.b, session=self.session_b, school_class=self.class_b, fee_heads=[head_b],
            title="B", due_date=fee_services.local_today(self.b) + timedelta(days=5))
        inv_b = Invoice.all_objects.get(school=self.b)
        self.overdue(self.inv1)
        Invoice.all_objects.filter(pk=inv_b.pk).update(
            due_date=fee_services.local_today(self.b) - timedelta(days=5))
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("communication:fee_reminders"))
        self.assertNotIn(inv_b.pk, [r["invoice"].pk for r in resp.context["rows"]])