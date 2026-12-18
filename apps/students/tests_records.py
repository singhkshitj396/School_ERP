import io
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit, fieldcrypto
from apps.hr.services import apply_secrets

from . import services
from .models import GuardianDocument, GuardianPersonal, StudentDocument, StudentPersonal

PW = erp_testkit.PW
PDF = b"%PDF-1.4 test"


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (10, 10), "blue").save(buf, "PNG")
    return buf.getvalue()


class RecBase(erp_testkit.BaseERPTest):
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

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = lambda code: Role.all_objects.get(school=cls.a, code=code)
        cls.principal = User.objects.create_user(
            "princ", "pr@example.com", PW, school=cls.a, role=role("principal"))
        cls.hr = User.objects.create_user(
            "hrm", "hr@example.com", PW, school=cls.a, role=role("hr_manager"))
        cls.stu = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Mina", roll=1)
        cls.stu2 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Other", roll=2)
        cls.stu_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        cls.guardian = services.add_guardian(
            cls.stu, name="Rajesh", relation="father", phone="9111111111", is_primary=True).guardian
        cls.guardian2 = services.add_guardian(
            cls.stu2, name="Sita", relation="mother", phone="9222222222").guardian
        cls.guardian_b = services.add_guardian(
            cls.stu_b, name="GB", relation="father", phone="9333333333").guardian

    def edit_data(self, **extra):
        d = {"admission_no": self.stu.admission_no, "first_name": "Mina", "last_name": "Pupil",
             "date_of_birth": "2018-01-01", "gender": "M", "blood_group": "", "address": "",
             "admission_date": "2026-04-15"}
        d.update(extra)
        return d

    def make_personal(self):
        p = StudentPersonal(school=self.a, student=self.stu)
        apply_secrets(p, aadhaar="234567890123", pan="ABCDE1234F")
        p.save()
        return p

    def make_guardian_personal(self):
        p = GuardianPersonal(school=self.a, guardian=self.guardian)
        apply_secrets(p, aadhaar="345678901234")
        p.save()
        return p


class RoleTests(RecBase):
    def test_default_roles(self):
        self.assertTrue(Role.all_objects.filter(school=self.a, code="hr_manager").exists())
        for perm in ("hr.reveal_ids", "students.reveal_ids", "students.view_personal", "hr.view_personal"):
            self.assertTrue(self.principal.has_erp_perm(perm), perm)
        self.assertTrue(self.hr.has_erp_perm("hr.reveal_ids"))
        self.assertFalse(self.hr.has_erp_perm("hr.payroll"))
        self.assertFalse(self.teacher_a.has_erp_perm("hr.reveal_ids"))
        self.assertFalse(self.teacher_a.has_erp_perm("students.view_personal"))


class PersonalTests(RecBase):
    def post(self, **extra):
        data = {"religion": "R", "category": "general", "nationality": "Indian",
                "previous_school": "", "medical_notes": "", "aadhaar": "2345 6789 0123",
                "pan": "abcde1234f"}
        data.update(extra)
        return self.client.post(reverse("students:personal_edit", args=[self.stu.pk]), data)

    def test_saved_encrypted_and_masked(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post().status_code, 302)
        p = StudentPersonal.all_objects.get(student=self.stu)
        self.assertNotIn("234567890123", p.aadhaar_enc)
        self.assertEqual(fieldcrypto.decrypt_text(p.aadhaar_enc), "234567890123")
        self.assertEqual(fieldcrypto.decrypt_text(p.pan_enc), "ABCDE1234F")
        resp = self.client.get(reverse("students:records", args=[self.stu.pk]))
        self.assertContains(resp, "XXXX XXXX 0123")
        self.assertNotContains(resp, "234567890123")
        self.assertNotContains(resp, "ABCDE1234F")

    def test_invalid_rejected(self):
        self.client.force_login(self.admin_a)
        for extra in ({"aadhaar": "123"}, {"pan": "bad"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.post(**extra).status_code, 200)
                self.assertFalse(StudentPersonal.all_objects.exists())

    def test_blank_keeps_and_clear_removes(self):
        self.client.force_login(self.admin_a)
        self.post()
        self.post(aadhaar="", pan="")
        p = StudentPersonal.all_objects.get(student=self.stu)
        self.assertEqual((p.aadhaar_last4, p.pan_last4), ("0123", "234F"))
        self.post(aadhaar="", pan="", clear_pan="on")
        p.refresh_from_db()
        self.assertEqual((p.aadhaar_last4, p.pan_last4, p.pan_enc), ("0123", "", ""))

    def test_permissions_and_scope(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("students:records", args=[self.stu.pk])).status_code, 403)
        self.assertEqual(self.post().status_code, 403)
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(reverse("students:records", args=[self.stu.pk])).status_code, 200)
        self.assertEqual(self.post().status_code, 403)  # principal can view, not edit
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(reverse("students:records", args=[self.stu.pk])).status_code, 404)


class GuardianTests(RecBase):
    def post(self, **extra):
        data = {"name": "Rajesh K", "email": "r@example.com", "occupation": "Farmer",
                "education": "B.A.", "annual_income": "250000", "address": "Village",
                "aadhaar": "345678901234", "pan": ""}
        data.update(extra)
        return self.client.post(
            reverse("students:guardian_details_edit", args=[self.guardian.pk]), data)

    def test_edit_details_and_core_fields(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post().status_code, 302)
        self.guardian.refresh_from_db()
        p = GuardianPersonal.all_objects.get(guardian=self.guardian)
        self.assertEqual((self.guardian.name, self.guardian.occupation), ("Rajesh K", "Farmer"))
        self.assertEqual((p.education, p.aadhaar_last4), ("B.A.", "1234"))
        self.assertEqual(self.guardian.phone, "9111111111")
        self.assertTrue(AuditLog.objects.filter(action="GUARDIAN_DETAILS_SAVED").exists())

    def test_negative_income_and_bad_aadhaar_rejected(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post(annual_income="-1").status_code, 200)
        self.assertEqual(self.post(aadhaar="1").status_code, 200)
        self.assertFalse(GuardianPersonal.all_objects.exists())

    def test_photo_upload_and_serving(self):
        self.client.force_login(self.admin_a)
        self.post(photo=SimpleUploadedFile("g.png", png_bytes()))
        p = GuardianPersonal.all_objects.get(guardian=self.guardian)
        self.assertTrue(p.photo.name)
        resp = self.client.get(reverse("students:guardian_photo", args=[self.guardian.pk]))
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        self.client.force_login(self.teacher_a)
        self.assertEqual(
            self.client.get(reverse("students:guardian_photo", args=[self.guardian.pk])).status_code, 403)

    def test_fake_photo_rejected(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post(photo=SimpleUploadedFile("g.png", b"nope")).status_code, 200)

    def test_other_school_guardian_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("students:guardian_details_edit", args=[self.guardian_b.pk]))
        self.assertEqual(resp.status_code, 404)


class StudentPhotoTests(RecBase):
    def upload(self):
        return self.client.post(
            reverse("students:edit", args=[self.stu.pk]),
            self.edit_data(photo=SimpleUploadedFile("me.png", png_bytes())))

    def test_stored_privately_and_access_rules(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.upload().status_code, 302)
        self.stu.refresh_from_db()
        self.assertTrue(self.stu.photo.name.startswith("student/"))
        self.assertTrue(self.stu.photo.storage.exists(self.stu.photo.name))
        url = reverse("students:photo", args=[self.stu.pk])
        resp = self.client.get(url)
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(url).status_code, 200)
        mine, _pw = services.create_guardian_login(self.guardian)
        self.client.force_login(mine)
        self.assertEqual(self.client.get(url).status_code, 200)
        other, _pw = services.create_guardian_login(self.guardian2)
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_fake_photo_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("students:edit", args=[self.stu.pk]),
            self.edit_data(photo=SimpleUploadedFile("me.png", b"not an image")))
        self.assertEqual(resp.status_code, 200)
        self.stu.refresh_from_db()
        self.assertFalse(self.stu.photo)


class DocumentTests(RecBase):
    def test_student_document_lifecycle(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:student_document_upload", args=[self.stu.pk]), {
            "doc_type": "birth_certificate", "title": "Birth cert",
            "file": SimpleUploadedFile("b.pdf", PDF)})
        self.assertEqual(resp.status_code, 302)
        doc = StudentDocument.all_objects.get()
        self.assertNotEqual(doc.file.name.rsplit("/", 1)[-1], "b.pdf")
        resp = self.client.get(reverse("students:document_file", args=["student", doc.pk]))
        self.assertEqual(b"".join(resp.streaming_content), PDF)
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        self.assertTrue(AuditLog.objects.filter(action="PERSON_DOCUMENT_VIEWED").exists())
        name, storage = doc.file.name, doc.file.storage
        self.client.post(reverse("students:document_delete", args=["student", doc.pk]))
        self.assertFalse(StudentDocument.all_objects.exists())
        self.assertFalse(storage.exists(name))

    def test_guardian_document_and_bad_files(self):
        self.client.force_login(self.admin_a)
        url = reverse("students:guardian_document_upload", args=[self.guardian.pk])
        self.client.post(url, {"doc_type": "aadhaar", "title": "x", "student": self.stu.pk,
                               "file": SimpleUploadedFile("a.exe", b"MZ")})
        self.client.post(url, {"doc_type": "aadhaar", "title": "x",
                               "file": SimpleUploadedFile("a.pdf", b"MZ fake")})
        self.assertEqual(GuardianDocument.all_objects.count(), 0)
        resp = self.client.post(url, {"doc_type": "aadhaar", "title": "Aadhaar", "student": self.stu.pk,
                                      "file": SimpleUploadedFile("a.pdf", PDF)})
        self.assertRedirects(resp, reverse("students:records", args=[self.stu.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(GuardianDocument.all_objects.count(), 1)

    def test_permissions_and_scope(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:student_document_upload", args=[self.stu.pk]), {
            "doc_type": "other", "title": "t", "file": SimpleUploadedFile("b.pdf", PDF)})
        doc = StudentDocument.all_objects.get()
        url = reverse("students:document_file", args=["student", doc.pk])
        for user in (self.teacher_a, self.hr):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("students:document_file", args=["bogus", doc.pk])).status_code, 404)


class RevealTests(RecBase):
    def reveal(self, which="aadhaar", password=PW, kind="student", pk=None):
        pk = pk or (self.stu.pk if kind == "student" else self.guardian.pk)
        return self.client.post(reverse("students:reveal", args=[kind, pk, which]),
                                {"password": password, "student": self.stu.pk})

    def test_principal_reveals_with_password(self):
        self.make_personal()
        self.client.force_login(self.principal)
        resp = self.reveal()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "2345 6789 0123")
        self.assertIn("no-store", resp["Cache-Control"])
        self.assertContains(self.reveal("pan"), "ABCDE1234F")
        self.assertTrue(AuditLog.objects.filter(action="ID_REVEALED").exists())
        self.assertFalse(AuditLog.objects.filter(message__contains="2345").exists())
        self.assertFalse(AuditLog.objects.filter(message__contains="ABCDE").exists())

    def test_guardian_reveal(self):
        self.make_guardian_personal()
        self.client.force_login(self.admin_a)
        self.assertContains(self.reveal(kind="guardian"), "3456 7890 1234")

    def test_wrong_password_denied_and_audited(self):
        self.make_personal()
        self.client.force_login(self.principal)
        resp = self.reveal(password="wrong")
        self.assertEqual(resp.status_code, 302)
        self.assertNotContains(self.client.get(resp["Location"]), "2345 6789")
        self.assertTrue(AuditLog.objects.filter(action="ID_REVEAL_DENIED").exists())
        self.assertEqual(self.reveal(password="").status_code, 302)

    def test_repeated_wrong_passwords_lock_account(self):
        self.make_personal()
        self.client.force_login(self.principal)
        for _ in range(5):
            self.reveal(password="wrong")
        self.principal.refresh_from_db()
        self.assertTrue(self.principal.is_locked())
        self.assertEqual(self.reveal().status_code, 302)  # even the right password is refused now

    def test_permissions_and_scope(self):
        self.make_personal()
        for user in (self.teacher_a, self.hr):
            self.client.force_login(user)
            self.assertEqual(self.reveal().status_code, 403)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.reveal().status_code, 404)

    def test_get_not_allowed_and_bad_field(self):
        self.make_personal()
        self.client.force_login(self.admin_a)
        url = reverse("students:reveal", args=["student", self.stu.pk, "aadhaar"])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.reveal(which="account").status_code, 404)
        self.assertEqual(self.reveal(kind="bogus").status_code, 404)

    def test_nothing_stored(self):
        StudentPersonal.all_objects.create(school=self.a, student=self.stu)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.reveal().status_code, 302)