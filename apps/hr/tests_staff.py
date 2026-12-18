import io
import shutil
import tempfile
from datetime import date
from unittest import mock

from cryptography.fernet import InvalidToken
from django.contrib.auth import authenticate
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.audit.models import AuditLog
from apps.core import fieldcrypto
from apps.tenants.models import SubscriptionPlan

from . import services
from .models import (
    LeaveRequest, StaffDocument, StaffFamilyMember, StaffPersonal, StaffProfile,
    StaffQualification,
)
from .tests import HRBase, PW, D

PDF = b"%PDF-1.4 test document"


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(buf, "PNG")
    return buf.getvalue()


class FileTestMixin:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tmp = tempfile.mkdtemp()
        cls._override = override_settings(PRIVATE_MEDIA_ROOT=cls._tmp)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._tmp, ignore_errors=True)
        super().tearDownClass()


class CryptoTests(SimpleTestCase):
    def test_roundtrip_and_hidden(self):
        token = fieldcrypto.encrypt_text("234567890123")
        self.assertNotIn("234567890123", token)
        self.assertEqual(fieldcrypto.decrypt_text(token), "234567890123")

    def test_tamper_detected(self):
        token = fieldcrypto.encrypt_text("x")
        with self.assertRaises(InvalidToken):
            fieldcrypto.decrypt_text(token[:-3] + ("AAA" if token[-3:] != "AAA" else "BBB"))


class SeparationTests(HRBase):
    def sep(self, user=None, **extra):
        data = {"status": "resigned", "left_on": "2025-06-15", "reason": "Moved city"}
        data.update(extra)
        return self.client.post(reverse("hr:staff_separate", args=[(user or self.teacher_a).pk]), data)

    def test_admin_separates(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.sep().status_code, 302)
        self.profile.refresh_from_db()
        self.teacher_a.refresh_from_db()
        self.assertEqual((self.profile.is_active, self.profile.employment_status), (False, "resigned"))
        self.assertEqual(self.profile.left_on, date(2025, 6, 15))
        self.assertFalse(self.teacher_a.is_active)
        self.assertIsNone(authenticate(username="teacher_a", password=PW))
        self.assertTrue(AuditLog.objects.filter(action="STAFF_SEPARATED").exists())

    def test_pending_leave_cancelled(self):
        req = self.make_leave(self.teacher_a, self.casual, date(2025, 7, 7), date(2025, 7, 7), 1, "pending")
        self.client.force_login(self.admin_a)
        self.sep()
        req.refresh_from_db()
        self.assertEqual(req.status, "cancelled")

    def test_validation(self):
        self.client.force_login(self.admin_a)
        for extra in ({"reason": ""}, {"left_on": "2999-01-01"}, {"left_on": "2024-12-31"},
                      {"status": "active"}):
            with self.subTest(extra=extra):
                self.sep(**extra)
                self.profile.refresh_from_db()
                self.assertTrue(self.profile.is_active)

    def test_cannot_separate_self(self):
        StaffProfile.all_objects.create(
            school=self.a, user=self.admin_a, employee_code="E9", joining_date=date(2025, 1, 1))
        self.client.force_login(self.admin_a)
        self.sep(user=self.admin_a)
        self.assertTrue(StaffProfile.all_objects.get(user=self.admin_a).is_active)

    def test_second_separation_changes_nothing(self):
        self.client.force_login(self.admin_a)
        self.sep()
        self.sep(reason="Other")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.left_reason, "Moved city")

    def test_permissions(self):
        for user in (self.teacher_a, self.accountant, self.principal):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("hr:staff_separate", args=[self.teacher_a.pk])).status_code, 403)

    def test_other_school_404(self):
        StaffProfile.all_objects.create(
            school=self.b, user=self.teacher_b, employee_code="B1", joining_date=date(2025, 1, 1))
        self.client.force_login(self.admin_a)
        self.assertEqual(self.sep(user=self.teacher_b).status_code, 404)

    def test_reinstate(self):
        self.client.force_login(self.admin_a)
        self.sep()
        self.client.post(reverse("hr:staff_reinstate", args=[self.teacher_a.pk]))
        self.profile.refresh_from_db()
        self.teacher_a.refresh_from_db()
        self.assertEqual((self.profile.is_active, self.profile.employment_status, self.profile.left_on),
                         (True, "active", None))
        self.assertTrue(self.teacher_a.is_active)
        self.assertTrue(AuditLog.objects.filter(action="STAFF_REINSTATED").exists())

    def test_reinstate_respects_plan_limit(self):
        self.client.force_login(self.admin_a)
        self.sep()
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_staff=0)
        self.client.post(reverse("hr:staff_reinstate", args=[self.teacher_a.pk]))
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.is_active)

    def test_new_profile_respects_plan_limit(self):
        clerk = User.objects.create_user(
            "clerk", "clerk@example.com", PW, school=self.a,
            role=Role.all_objects.get(school=self.a, code="librarian"))
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_staff=1)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("hr:profile_edit", args=[clerk.pk]), {
            "employee_code": "E5", "joining_date": "2025-02-01", "basic_salary": "1",
            "allowances": "0", "deductions": "0"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(StaffProfile.all_objects.filter(user=clerk).exists())


class PayrollSeparationTests(HRBase):
    def test_mid_month_leaver_paid_until_last_day(self):
        services.separate_staff(self.profile, status="resigned", left_on=date(2025, 6, 15),
                                reason="x", by=self.admin_a)
        self.generate()
        s = self.slip()
        self.assertEqual((s.working_days, s.net_pay), (12, D("29000.00")))

    def test_leaver_before_month_excluded(self):
        services.separate_staff(self.profile, status="resigned", left_on=date(2025, 5, 31),
                                reason="x", by=self.admin_a)
        with self.assertRaises(services.HRError):
            self.generate()

    def test_later_leaver_still_paid_for_earlier_month(self):
        services.separate_staff(self.profile, status="retired", left_on=date(2025, 7, 10),
                                reason="x", by=self.admin_a)
        self.generate()
        self.assertEqual(self.slip().working_days, 25)


class StaffListTests(HRBase):
    def rows(self, **params):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("hr:staff_list"), params)
        self.assertEqual(resp.status_code, 200)
        return {r["user"].pk for r in resp.context["rows"]}

    def test_left_staff_hidden_by_default_and_shown_in_left(self):
        services.separate_staff(self.profile, status="resigned", left_on=date(2025, 6, 15),
                                reason="x", by=self.admin_a)
        self.assertNotIn(self.teacher_a.pk, self.rows())
        self.assertIn(self.teacher_a.pk, self.rows(status="left"))
        self.assertIn(self.teacher_a.pk, self.rows(status="all"))

    def test_role_filter(self):
        ids = self.rows(role="teacher")
        self.assertIn(self.teacher_a.pk, ids)
        self.assertNotIn(self.accountant.pk, ids)

    def test_on_leave_filter(self):
        today = att.local_today(self.a)
        self.make_leave(self.teacher_a, self.casual, today, today, 1, "approved")
        self.assertEqual(self.rows(status="on_leave"), {self.teacher_a.pk})


class PersonalTests(HRBase):
    def data(self, **extra):
        d = {"date_of_birth": "1990-01-01", "gender": "M", "personal_phone": "9876543210",
             "personal_email": "p@example.com", "current_address": "x", "permanent_address": "y",
             "emergency_name": "E", "emergency_phone": "9876543211", "bank_holder_name": "T",
             "bank_name": "SBI", "bank_ifsc": "sbin0001234", "aadhaar": "2345 6789 0123",
             "pan": "abcde1234f", "bank_account": "123456789012"}
        d.update(extra)
        return d

    def post(self, **extra):
        return self.client.post(reverse("hr:personal_edit", args=[self.teacher_a.pk]), self.data(**extra))

    def test_saved_encrypted_and_normalised(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post().status_code, 302)
        p = StaffPersonal.all_objects.get(profile=self.profile)
        self.assertNotIn("234567890123", p.aadhaar_enc)
        self.assertEqual(fieldcrypto.decrypt_text(p.aadhaar_enc), "234567890123")
        self.assertEqual(fieldcrypto.decrypt_text(p.pan_enc), "ABCDE1234F")
        self.assertEqual((p.aadhaar_last4, p.pan_last4, p.bank_account_last4), ("0123", "234F", "9012"))
        self.assertEqual(p.bank_ifsc, "SBIN0001234")

    def test_invalid_values_rejected(self):
        self.client.force_login(self.admin_a)
        for extra in ({"aadhaar": "123"}, {"pan": "bad"}, {"bank_ifsc": "x"},
                      {"bank_account": "12"}, {"personal_phone": "12"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.post(**extra).status_code, 200)
                self.assertFalse(StaffPersonal.all_objects.exists())

    def test_blank_keeps_and_clear_removes(self):
        self.client.force_login(self.admin_a)
        self.post()
        self.post(aadhaar="", pan="", bank_account="")
        p = StaffPersonal.all_objects.get(profile=self.profile)
        self.assertEqual((p.aadhaar_last4, p.pan_last4), ("0123", "234F"))
        self.post(aadhaar="", pan="", bank_account="", clear_aadhaar="on")
        p.refresh_from_db()
        self.assertEqual((p.aadhaar_enc, p.aadhaar_last4, p.pan_last4), ("", "", "234F"))

    def test_detail_shows_only_masked_numbers(self):
        self.client.force_login(self.admin_a)
        self.post()
        resp = self.client.get(reverse("hr:staff_detail", args=[self.teacher_a.pk]))
        self.assertContains(resp, "XXXX XXXX 0123")
        self.assertNotContains(resp, "234567890123")
        self.assertNotContains(resp, "ABCDE1234F")

    def test_permissions_and_scope(self):
        url = reverse("hr:staff_detail", args=[self.teacher_a.pk])
        for user in (self.teacher_a, self.accountant):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(url).status_code, 200)
        edit = reverse("hr:personal_edit", args=[self.teacher_a.pk])
        self.assertEqual(self.client.post(edit, self.data()).status_code, 403)  # view only
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)


class QualificationFamilyTests(HRBase):
    def test_add_and_remove(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("hr:qualification_add", args=[self.teacher_a.pk]), {
            "kind": "education", "title": "B.Ed", "institution": "XYZ", "year": "2012", "details": ""})
        self.client.post(reverse("hr:family_add", args=[self.teacher_a.pk]), {
            "name": "Spouse", "relation": "Wife", "phone": "9876543210", "is_dependent": "on"})
        q = StaffQualification.all_objects.get()
        f = StaffFamilyMember.all_objects.get()
        self.assertTrue(f.is_dependent)
        self.client.post(reverse("hr:qualification_delete", args=[q.pk]))
        self.client.post(reverse("hr:family_delete", args=[f.pk]))
        self.assertEqual(StaffQualification.all_objects.count() + StaffFamilyMember.all_objects.count(), 0)

    def test_invalid_year_and_other_school(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("hr:qualification_add", args=[self.teacher_a.pk]), {
            "kind": "education", "title": "X", "year": "1800"})
        self.assertEqual(StaffQualification.all_objects.count(), 0)
        StaffProfile.all_objects.create(
            school=self.b, user=self.teacher_b, employee_code="B1", joining_date=date(2025, 1, 1))
        resp = self.client.post(reverse("hr:qualification_add", args=[self.teacher_b.pk]), {
            "kind": "education", "title": "X"})
        self.assertEqual(resp.status_code, 404)


class DocumentTests(FileTestMixin, HRBase):
    def upload(self, name="id.pdf", content=PDF, user=None, **extra):
        data = {"doc_type": "aadhaar", "title": "Aadhaar front",
                "file": SimpleUploadedFile(name, content)}
        data.update(extra)
        return self.client.post(reverse("hr:document_upload", args=[(user or self.teacher_a).pk]), data)

    def test_upload_download_delete(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.upload().status_code, 302)
        doc = StaffDocument.all_objects.get()
        self.assertTrue(doc.file.name.endswith(".pdf"))
        self.assertNotIn("id.pdf", doc.file.name)
        resp = self.client.get(reverse("hr:document_file", args=[doc.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), PDF)
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(AuditLog.objects.filter(action="STAFF_DOCUMENT_VIEWED").exists())
        name, storage = doc.file.name, doc.file.storage
        self.client.post(reverse("hr:document_delete", args=[doc.pk]))
        self.assertFalse(StaffDocument.all_objects.exists())
        self.assertFalse(storage.exists(name))

    def test_bad_files_rejected(self):
        self.client.force_login(self.admin_a)
        self.upload(name="x.exe", content=b"MZ")
        self.upload(name="fake.pdf", content=b"MZ not a pdf")
        self.upload(name="fake.jpg", content=png_bytes())
        with mock.patch("apps.core.uploads.MAX_DOCUMENT_BYTES", 10):
            self.upload(name="big.pdf", content=PDF)
        self.assertEqual(StaffDocument.all_objects.count(), 0)

    def test_permissions(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.upload().status_code, 403)
        self.client.force_login(self.admin_a)
        self.upload()
        doc = StaffDocument.all_objects.get()
        url = reverse("hr:document_file", args=[doc.pk])
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.principal)  # has hr.view_personal since 6a-3
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        resp.close()

    def test_other_school_cannot_open(self):
        self.client.force_login(self.admin_a)
        self.upload()
        doc = StaffDocument.all_objects.get()
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(reverse("hr:document_file", args=[doc.pk])).status_code, 404)

    def test_photo_upload_and_serving(self):
        self.client.force_login(self.admin_a)
        data = {"employee_code": "E1", "designation": "", "department": "",
                "joining_date": "2025-01-01", "basic_salary": "25000", "allowances": "5000",
                "deductions": "1000", "photo": SimpleUploadedFile("me.png", png_bytes())}
        self.assertEqual(self.client.post(reverse("hr:profile_edit", args=[self.teacher_a.pk]), data).status_code, 302)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.photo.name)
        resp = self.client.get(reverse("hr:staff_photo", args=[self.teacher_a.pk]))
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("hr:staff_photo", args=[self.teacher_a.pk])).status_code, 403)

    def test_fake_photo_rejected(self):
        self.client.force_login(self.admin_a)
        data = {"employee_code": "E1", "joining_date": "2025-01-01", "basic_salary": "1",
                "allowances": "0", "deductions": "0",
                "photo": SimpleUploadedFile("me.png", b"not an image")}
        self.assertEqual(self.client.post(reverse("hr:profile_edit", args=[self.teacher_a.pk]), data).status_code, 200)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.photo)