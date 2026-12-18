from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.fees import services as fee_services
from apps.students import services as student_services
from apps.students.models import Enrollment, Student

from . import services
from .models import Certificate

PW = erp_testkit.PW
make_student = erp_testkit.make_student


class CertBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.principal = User.objects.create_user(
            "pr", "pr@example.com", PW, school=cls.a, role=Role.all_objects.get(school=cls.a, code="principal"))
        cls.s1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        student_services.add_guardian(cls.s1, name="Mr Verma", relation="father", phone="9111111111", is_primary=True)
        student_services.add_guardian(cls.s1, name="Mrs Verma", relation="mother", phone="9222222222")

    def today(self):
        return fee_services.local_today(self.a)

    def issue(self, kind="bonafide", student=None, **extra):
        values = {}
        if kind == "bonafide":
            values["purpose"] = "a passport application"
        if kind in ("character", "transfer"):
            values["conduct"] = "Good"
        if kind == "transfer":
            values["leaving_date"] = self.today()
        values.update(extra)
        return services.issue_certificate(
            school=self.a, kind=kind, admission_no=(student or self.s1).admission_no, by=self.admin_a, **values)


class IssueServiceTests(CertBase):
    def test_serials_are_per_type_and_per_school(self):
        self.assertEqual(self.issue().serial_no, "BON/00001")
        self.assertEqual(self.issue().serial_no, "BON/00002")
        self.assertEqual(self.issue("character").serial_no, "CHR/00001")
        self.assertEqual(self.issue("transfer").serial_no, "TC/00001")
        other = services.issue_certificate(school=self.b, kind="bonafide", admission_no=self.s_b.admission_no,
                                           by=self.admin_b, purpose="a bank account")
        self.assertEqual(other.serial_no, "BON/00001")

    def test_snapshot_content(self):
        d = self.issue().data
        self.assertEqual((d["name"], d["father"], d["mother"]), ("Asha Pupil", "Mr Verma", "Mrs Verma"))
        self.assertEqual((d["class_name"], d["section_name"], d["session_name"]), ("Class 1", "A", "2026-27"))
        self.assertEqual(d["dob"], "2018-01-01")
        bare = self.issue(student=self.s2).data
        self.assertEqual((bare["father"], bare["guardian"]), ("", ""))

    def test_display_words_follow_gender(self):
        self.assertEqual(services.display_context(self.issue())["word"], "son of")
        Student.all_objects.filter(pk=self.s2.pk).update(gender="F")
        self.assertEqual(services.display_context(self.issue(student=self.s2))["pronoun"], "her")
        Student.all_objects.filter(pk=self.s_b.pk).update(gender="O")
        cert = services.issue_certificate(school=self.b, kind="bonafide", admission_no=self.s_b.admission_no,
                                          by=self.admin_b, purpose="x")
        self.assertEqual(services.display_context(cert)["word"], "ward of")

    def test_rules(self):
        from datetime import timedelta
        cases = [
            ("unknown student", dict(kind="bonafide", admission_no="ZZZ", purpose="x")),
            ("bonafide needs purpose", dict(kind="bonafide", purpose=" ")),
            ("character needs conduct", dict(kind="character", conduct="")),
            ("conduct must be a known grade", dict(kind="character", conduct="Superb")),
            ("transfer needs a date", dict(kind="transfer", conduct="Good", leaving_date=None)),
            ("transfer date not in the future", dict(kind="transfer", conduct="Good",
                                                     leaving_date=self.today() + timedelta(days=1))),
            ("bad kind", dict(kind="diploma")),
        ]
        for label, kwargs in cases:
            with self.subTest(case=label):
                kwargs.setdefault("admission_no", self.s1.admission_no)
                with self.assertRaises(services.CertificateError):
                    services.issue_certificate(school=self.a, by=self.admin_a, **kwargs)
        self.assertEqual(Certificate.all_objects.count(), 0)

    def test_withdrawn_student_and_missing_class_record(self):
        student_services.change_status(student=self.s2, new_status="withdrawn", reason="x", user=None)
        with self.assertRaises(services.CertificateError):
            self.issue("bonafide", self.s2)
        self.assertEqual(self.issue("character", self.s2).kind, "character")
        self.assertEqual(self.issue("transfer", self.s2).kind, "transfer")
        Enrollment.all_objects.filter(student=self.s1).delete()
        with self.assertRaises(services.CertificateError):
            self.issue("character")

    def test_one_active_transfer_certificate_and_revoke(self):
        first = self.issue("transfer")
        with self.assertRaises(services.CertificateError):
            self.issue("transfer")
        with self.assertRaises(services.CertificateError):
            services.revoke_certificate(first, reason="  ")
        revoked = services.revoke_certificate(first, reason="Issued by mistake")
        self.assertEqual((revoked.revoked_reason, bool(revoked.revoked_at)), ("Issued by mistake", True))
        with self.assertRaises(services.CertificateError):
            services.revoke_certificate(first, reason="again")
        self.assertEqual(self.issue("transfer").serial_no, "TC/00002")

    def test_certificates_cannot_be_deleted(self):
        with self.assertRaises(ValueError):
            self.issue().delete()


class ViewTests(CertBase):
    def post_issue(self, **extra):
        data = {"kind": "bonafide", "admission_no": self.s1.admission_no, "purpose": "a bank account"}
        data.update(extra)
        return self.client.post(reverse("certificates:issue"), data)

    def test_issue_view_and_audit(self):
        self.client.force_login(self.principal)
        self.assertEqual(self.post_issue().status_code, 302)
        cert = Certificate.all_objects.get()
        self.assertEqual((cert.serial_no, cert.issued_by_id), ("BON/00001", self.principal.pk))
        self.assertTrue(AuditLog.objects.filter(action="CERTIFICATE_ISSUED").exists())
        self.assertEqual(self.post_issue(purpose="").status_code, 200)
        self.assertEqual(self.post_issue(admission_no="ZZZ").status_code, 200)
        self.assertEqual(Certificate.all_objects.count(), 1)

    def test_print_marks_duplicates_and_uses_the_frozen_data(self):
        cert = self.issue()
        self.client.force_login(self.principal)
        first = self.client.get(reverse("certificates:print", args=[cert.pk]))
        self.assertContains(first, "Asha Pupil")
        self.assertContains(first, "BON/00001")
        self.assertContains(first, "data:image/png;base64,")
        self.assertNotContains(first, "DUPLICATE COPY")
        Student.all_objects.filter(pk=self.s1.pk).update(first_name="Changed")
        second = self.client.get(reverse("certificates:print", args=[cert.pk]))
        self.assertContains(second, "DUPLICATE COPY")
        self.assertContains(second, "Asha Pupil")
        self.assertNotContains(second, "Changed")
        cert.refresh_from_db()
        self.assertEqual(cert.copies_printed, 2)
        self.assertTrue(AuditLog.objects.filter(action="CERTIFICATE_PRINTED").exists())

    def test_transfer_certificate_layout_and_revoked_print_refused(self):
        cert = self.issue("transfer", leaving_reason="Moved to another city")
        self.client.force_login(self.principal)
        page = self.client.get(reverse("certificates:print", args=[cert.pk]))
        self.assertContains(page, "Date of leaving")
        self.assertContains(page, "Moved to another city")
        self.client.post(reverse("certificates:revoke", args=[cert.pk]), {"reason": "Wrong class"})
        self.assertEqual(self.client.get(reverse("certificates:print", args=[cert.pk])).status_code, 302)
        cert.refresh_from_db()
        self.assertEqual(cert.copies_printed, 1)
        self.assertTrue(AuditLog.objects.filter(action="CERTIFICATE_REVOKED").exists())

    def test_list_filters(self):
        self.issue()
        self.issue("character", self.s2)
        self.client.force_login(self.principal)
        serials = lambda **p: {c.serial_no for c in self.client.get(reverse("certificates:list"), p).context["page"]}
        self.assertEqual(serials(), {"BON/00001", "CHR/00001"})
        self.assertEqual(serials(kind="character"), {"CHR/00001"})
        self.assertEqual(serials(q="asha"), {"BON/00001"})
        self.assertEqual(serials(q="CHR/"), {"CHR/00001"})

    def test_permissions_and_scope(self):
        cert = self.issue()
        other = services.issue_certificate(school=self.b, kind="bonafide", admission_no=self.s_b.admission_no,
                                           by=self.admin_b, purpose="x")
        for user in (self.teacher_a,):
            self.client.force_login(user)
            for name, args in (("list", []), ("issue", []), ("print", [cert.pk])):
                self.assertEqual(self.client.get(reverse(f"certificates:{name}", args=args)).status_code, 403)
            self.assertEqual(self.client.post(reverse("certificates:revoke", args=[cert.pk]),
                                              {"reason": "x"}).status_code, 403)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("certificates:print", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("certificates:revoke", args=[other.pk]),
                                          {"reason": "x"}).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("certificates:list")).status_code, 302)


class VerifyTests(CertBase):
    def url(self, cert):
        return reverse("certificates:verify", args=[cert.token])

    def test_valid_certificate_shows_only_safe_details(self):
        cert = self.issue()
        resp = self.client.get(self.url(cert))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["state"], "valid")
        self.assertContains(resp, "Genuine certificate")
        self.assertContains(resp, "Asha Pupil")
        self.assertContains(resp, "BON/00001")
        for private in ("9111111111", "2018", "Mr Verma"):
            self.assertNotContains(resp, private)
        self.assertIn("no-store", resp["Cache-Control"])
        self.assertEqual(resp["Referrer-Policy"], "no-referrer")

    def test_revoked_unknown_and_methods(self):
        cert = self.issue()
        services.revoke_certificate(cert, reason="Cancelled")
        resp = self.client.get(self.url(cert))
        self.assertEqual(resp.context["state"], "revoked")
        self.assertContains(resp, "not valid")
        self.assertNotContains(resp, "Asha")
        unknown = self.client.get(reverse("certificates:verify", args=["nosuchtoken"]))
        self.assertContains(unknown, "not recognised", status_code=404)
        self.assertEqual(self.client.post(self.url(cert)).status_code, 405)