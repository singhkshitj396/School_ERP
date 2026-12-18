import os
import re
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import authenticate
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.tenants.models import School, SubscriptionPlan

from . import otp_service
from .models import OneTimeCode, Role, User

PW = "Pass@12345"


class FakeGateway:
    def __init__(self):
        self.sent = []

    def send(self, to, message):
        self.sent.append((to, message))


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        plan = SubscriptionPlan.objects.create(
            name="Basic", code="basic", max_students=100, max_staff=10
        )
        cls.a = School.objects.create(name="School A", code="a", plan=plan)
        cls.b = School.objects.create(name="School B", code="b", plan=plan)
        cls.admin_role_a = Role.all_objects.get(school=cls.a, code="school_admin")
        cls.teacher_role_a = Role.all_objects.get(school=cls.a, code="teacher")
        cls.teacher_role_b = Role.all_objects.get(school=cls.b, code="teacher")
        cls.admin_role_b = Role.all_objects.get(school=cls.b, code="school_admin")
        cls.admin_a = User.objects.create_user(
            "admin_a", "admin_a@example.com", PW, school=cls.a,
            role=cls.admin_role_a, phone="9876543210",
        )
        cls.teacher_a = User.objects.create_user(
            "teacher_a", "teacher_a@example.com", PW, school=cls.a, role=cls.teacher_role_a
        )
        cls.admin_b = User.objects.create_user(
            "admin_b", "admin_b@example.com", PW, school=cls.b, role=cls.admin_role_b
        )


class PasswordLoginTests(Base):
    def test_login_by_username(self):
        self.assertEqual(authenticate(username="admin_a", password=PW), self.admin_a)

    def test_login_by_email_case_insensitive(self):
        self.assertEqual(authenticate(username="ADMIN_A@example.com", password=PW), self.admin_a)

    def test_login_by_phone_variants(self):
        for ident in ("9876543210", "+919876543210", "98765 43210"):
            with self.subTest(ident=ident):
                self.assertEqual(authenticate(username=ident, password=PW), self.admin_a)

    def test_wrong_password(self):
        self.assertIsNone(authenticate(username="admin_a", password="nope"))

    def test_unknown_permission_rejected(self):
        self.client.force_login(self.admin_a)
        before = list(Role.all_objects.get(pk=self.teacher_role_a.pk).permissions)
        self.client.post(
            reverse("accounts:role_edit", args=[self.teacher_role_a.pk]), {"perm": ["hack.everything"]}
        )
        after = list(Role.all_objects.get(pk=self.teacher_role_a.pk).permissions)
        self.assertEqual(after, before)
        self.assertNotIn("hack.everything", after)

    def test_ambiguous_email_refused(self):
        User.objects.create_user("dup", "admin_a@example.com", PW, school=self.a)
        self.assertIsNone(authenticate(username="admin_a@example.com", password=PW))

    def test_lockout_after_repeated_failures(self):
        for _ in range(settings.MAX_FAILED_LOGINS):
            authenticate(username="admin_a", password="wrong")
        self.admin_a.refresh_from_db()
        self.assertTrue(self.admin_a.is_locked())
        self.assertIsNone(authenticate(username="admin_a", password=PW))
        self.assertTrue(AuditLog.objects.filter(action="ACCOUNT_LOCKED", user=self.admin_a).exists())

    def test_lock_expires_and_counter_resets(self):
        User.objects.filter(pk=self.admin_a.pk).update(
            locked_until=timezone.now() - timedelta(minutes=1), failed_login_count=3
        )
        self.assertEqual(authenticate(username="admin_a", password=PW), self.admin_a)
        self.admin_a.refresh_from_db()
        self.assertEqual(self.admin_a.failed_login_count, 0)
        self.assertIsNone(self.admin_a.locked_until)

    def test_success_resets_counter(self):
        authenticate(username="admin_a", password="wrong")
        authenticate(username="admin_a", password=PW)
        self.admin_a.refresh_from_db()
        self.assertEqual(self.admin_a.failed_login_count, 0)

    def test_inactive_user_cannot_login(self):
        User.objects.filter(pk=self.admin_a.pk).update(is_active=False)
        self.assertIsNone(authenticate(username="admin_a", password=PW))

    def test_login_view(self):
        resp = self.client.post(reverse("accounts:login"), {"username": "admin_a", "password": PW})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_view_bad_password(self):
        resp = self.client.post(reverse("accounts:login"), {"username": "admin_a", "password": "bad"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)


class OTPTests(Base):
    def _code(self):
        return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)

    def test_email_otp_login(self):
        resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "admin_a@example.com"})
        self.assertRedirects(resp, reverse("accounts:otp_verify"))
        self.assertEqual(len(mail.outbox), 1)
        code = self._code()
        otp = OneTimeCode.objects.get(user=self.admin_a)
        self.assertNotEqual(otp.code_hash, code)
        self.assertIn("$", otp.code_hash)
        resp = self.client.post(reverse("accounts:otp_verify"), {"code": code})
        self.assertRedirects(resp, reverse("dashboard:home"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.admin_a.pk)

    def test_wrong_code_rejected(self):
        self.client.post(reverse("accounts:otp_request"), {"identifier": "admin_a@example.com"})
        code = self._code()
        wrong = "000000" if code != "000000" else "111111"
        resp = self.client.post(reverse("accounts:otp_verify"), {"code": wrong})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_code_is_single_use(self):
        otp_service.issue_otp(self.admin_a, "email")
        code = self._code()
        self.assertTrue(otp_service.verify_otp(self.admin_a, code))
        self.assertFalse(otp_service.verify_otp(self.admin_a, code))

    def test_attempt_limit_burns_code(self):
        otp_service.issue_otp(self.admin_a, "email")
        code = self._code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(settings.OTP_MAX_ATTEMPTS):
            self.assertFalse(otp_service.verify_otp(self.admin_a, wrong))
        self.assertFalse(otp_service.verify_otp(self.admin_a, code))

    def test_expired_code(self):
        otp_service.issue_otp(self.admin_a, "email")
        code = self._code()
        OneTimeCode.objects.filter(user=self.admin_a).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertFalse(otp_service.verify_otp(self.admin_a, code))

    def test_new_code_invalidates_old(self):
        with override_settings(OTP_RESEND_COOLDOWN_SECONDS=0):
            otp_service.issue_otp(self.admin_a, "email")
            first = self._code()
            otp_service.issue_otp(self.admin_a, "email")
            second = self._code()
        if first != second:
            self.assertFalse(otp_service.verify_otp(self.admin_a, first))
        self.assertTrue(otp_service.verify_otp(self.admin_a, second))

    def test_resend_cooldown(self):
        otp_service.issue_otp(self.admin_a, "email")
        with self.assertRaises(otp_service.OTPRateLimited):
            otp_service.issue_otp(self.admin_a, "email")

    @override_settings(OTP_RESEND_COOLDOWN_SECONDS=0, OTP_MAX_PER_HOUR=2)
    def test_hourly_cap(self):
        otp_service.issue_otp(self.admin_a, "email")
        otp_service.issue_otp(self.admin_a, "email")
        with self.assertRaises(otp_service.OTPRateLimited):
            otp_service.issue_otp(self.admin_a, "email")

    def test_sms_not_configured_is_reported_not_faked(self):
        with mock.patch.dict(os.environ, {"SMS_PROVIDER": ""}):
            resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "9876543210"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not configured")
        self.assertEqual(OneTimeCode.objects.count(), 0)

    def test_sms_otp_with_gateway(self):
        gw = FakeGateway()
        with mock.patch("integrations.sms.get_gateway", return_value=gw):
            resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "9876543210"})
        self.assertRedirects(resp, reverse("accounts:otp_verify"))
        self.assertEqual(len(gw.sent), 1)
        self.assertEqual(gw.sent[0][0], "9876543210")
        code = re.search(r"\b(\d{6})\b", gw.sent[0][1]).group(1)
        resp = self.client.post(reverse("accounts:otp_verify"), {"code": code})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.admin_a.pk)

    def test_unknown_identifier_gets_same_response_and_no_mail(self):
        resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "nobody@example.com"})
        self.assertRedirects(resp, reverse("accounts:otp_verify"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(OneTimeCode.objects.count(), 0)
        resp = self.client.post(reverse("accounts:otp_verify"), {"code": "123456"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_delivery_failure_reported_and_code_rolled_back(self):
        with mock.patch("apps.accounts.otp_service.send_mail", side_effect=OSError("smtp down")):
            resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "admin_a@example.com"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "could not deliver")
        self.assertEqual(OneTimeCode.objects.count(), 0)

    def test_verify_without_request_redirects(self):
        resp = self.client.get(reverse("accounts:otp_verify"))
        self.assertRedirects(resp, reverse("accounts:otp_request"))

    def test_invalid_identifier_rejected(self):
        resp = self.client.post(reverse("accounts:otp_request"), {"identifier": "abc"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)


class RBACTests(Base):
    def test_has_erp_perm(self):
        self.assertTrue(self.admin_a.has_erp_perm("audit.view"))
        self.assertFalse(self.teacher_a.has_erp_perm("audit.view"))

    def test_role_from_other_school_grants_nothing(self):
        user = User.objects.create_user("mixed", password=PW, school=self.a, role=self.admin_role_b)
        self.assertFalse(user.has_erp_perm("audit.view"))

    def test_default_roles_created_for_new_school(self):
        c = School.objects.create(name="School C", code="c", plan=self.a.plan)
        codes = set(Role.all_objects.filter(school=c).values_list("code", flat=True))
        self.assertIn("school_admin", codes)
        self.assertIn("teacher", codes)

    def test_teacher_forbidden_from_user_list(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("accounts:user_list")).status_code, 403)

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse("accounts:user_list"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    def test_admin_user_list_only_own_school(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("accounts:user_list"))
        self.assertContains(resp, "admin_a")
        self.assertNotContains(resp, "admin_b")

    def test_role_edit_other_school_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("accounts:role_edit", args=[self.teacher_role_b.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_school_admin_role_cannot_be_edited(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("accounts:role_edit", args=[self.admin_role_a.pk]), {"perm": []})
        self.admin_role_a.refresh_from_db()
        self.assertEqual(self.admin_role_a.permissions, ["*"])

    def test_permission_matrix_save_and_audit(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("accounts:role_edit", args=[self.teacher_role_a.pk]), {"perm": ["audit.view"]}
        )
        self.assertEqual(resp.status_code, 302)
        self.teacher_role_a.refresh_from_db()
        self.assertEqual(self.teacher_role_a.permissions, ["audit.view"])
        self.assertTrue(AuditLog.objects.filter(action="ROLE_PERMISSIONS_CHANGED").exists())
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("audit:list")).status_code, 200)

    def test_unknown_permission_rejected(self):
        self.client.force_login(self.admin_a)
        before = list(Role.all_objects.get(pk=self.teacher_role_a.pk).permissions)
        self.client.post(
            reverse("accounts:role_edit", args=[self.teacher_role_a.pk]), {"perm": ["hack.everything"]}
        )
        after = list(Role.all_objects.get(pk=self.teacher_role_a.pk).permissions)
        self.assertEqual(after, before)
        self.assertNotIn("hack.everything", after)

    def test_custom_role_create_and_delete(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("accounts:role_create"), {"name": "Lab Assistant"})
        role = Role.all_objects.get(school=self.a, code="lab-assistant")
        self.assertFalse(role.is_system)
        self.client.post(reverse("accounts:role_delete", args=[role.pk]))
        self.assertFalse(Role.all_objects.filter(pk=role.pk).exists())

    def test_system_role_cannot_be_deleted(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("accounts:role_delete", args=[self.teacher_role_a.pk]))
        self.assertTrue(Role.all_objects.filter(pk=self.teacher_role_a.pk).exists())

    def _user_data(self, **extra):
        data = {
            "username": "new_t", "first_name": "N", "last_name": "T",
            "email": "n@example.com", "phone": "", "role": self.teacher_role_a.pk,
            "is_active": "on", "password": "Str0ng#Pass99",
        }
        data.update(extra)
        return data

    def test_user_create(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("accounts:user_create"), self._user_data())
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="new_t")
        self.assertEqual(user.school_id, self.a.pk)
        self.assertEqual(user.role_id, self.teacher_role_a.pk)
        self.assertTrue(user.check_password("Str0ng#Pass99"))
        self.assertFalse(user.is_superuser)

    def test_user_create_with_other_school_role_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("accounts:user_create"), self._user_data(role=self.teacher_role_b.pk)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="new_t").exists())

    def test_duplicate_email_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("accounts:user_create"), self._user_data(email="teacher_a@example.com")
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="new_t").exists())

    def test_user_edit_other_school_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("accounts:user_edit", args=[self.admin_b.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_admin_cannot_change_own_role_via_form(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("accounts:user_edit", args=[self.admin_a.pk]))
        self.assertNotIn("role", resp.context["form"].fields)


class AuditTests(Base):
    def test_login_logged(self):
        self.client.post(reverse("accounts:login"), {"username": "admin_a", "password": PW})
        self.assertTrue(AuditLog.objects.filter(action="LOGIN", user=self.admin_a).exists())

    def test_failed_login_logged(self):
        self.client.post(reverse("accounts:login"), {"username": "admin_a", "password": "bad"})
        self.assertTrue(AuditLog.objects.filter(action="LOGIN_FAILED", username="admin_a").exists())

    def test_entries_are_immutable(self):
        entry = AuditLog.objects.create(action="X", message="m")
        entry.message = "changed"
        with self.assertRaises(ValueError):
            entry.save()
        with self.assertRaises(ValueError):
            entry.delete()

    def test_audit_list_scoped_to_school(self):
        AuditLog.objects.create(action="T", school=self.a, message="marker-for-school-a")
        AuditLog.objects.create(action="T", school=self.b, message="marker-for-school-b")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("audit:list"))
        self.assertContains(resp, "marker-for-school-a")
        self.assertNotContains(resp, "marker-for-school-b")

    def test_audit_list_forbidden_for_teacher(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("audit:list")).status_code, 403)