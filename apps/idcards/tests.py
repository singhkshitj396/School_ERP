from datetime import date, timedelta

from django.core.files.base import ContentFile
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from apps.attendance import services as att
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.hr import services as hr_services
from apps.hr.models import StaffPersonal
from apps.hr.tests import HRBase
from apps.hr.tests_staff import FileTestMixin, png_bytes
from apps.students import services as student_services

from . import services
from .models import IDCard


class AgeTests(SimpleTestCase):
    def test_age_on(self):
        self.assertEqual(services.age_on(date(2018, 6, 15), date(2026, 6, 14)), 7)
        self.assertEqual(services.age_on(date(2018, 6, 15), date(2026, 6, 15)), 8)
        self.assertIsNone(services.age_on(None, date(2026, 1, 1)))


class BaseUrlTests(SimpleTestCase):
    def test_setting_wins(self):
        request = RequestFactory().get("/")
        with override_settings(PUBLIC_BASE_URL="https://erp.example.com/"):
            self.assertEqual(services.public_base(request), "https://erp.example.com")
            self.assertEqual(services.verify_url(request, "abc"),
                             "https://erp.example.com/idcards/verify/abc/")

    def test_falls_back_to_request(self):
        with override_settings(PUBLIC_BASE_URL=""):
            self.assertEqual(services.public_base(RequestFactory().get("/")), "http://testserver")

    def test_qr_is_png_data_uri(self):
        self.assertTrue(services.qr_data_uri("https://x.test/a").startswith("data:image/png;base64,"))


class CardBase(HRBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.stu1 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.stu2 = erp_testkit.make_student(cls.a, cls.class2, cls.sec2, first="Ben", roll=1)
        cls.stu_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        student_services.add_guardian(
            cls.stu1, name="Mr Asha", relation="father", phone="9111111111", is_primary=True)
        student_services.add_guardian(
            cls.stu1, name="Mrs Asha", relation="mother", phone="9222222222")

    def today(self):
        return att.local_today(self.a)

    def issue_student(self, student=None):
        return services.issue_card(
            school=self.a, kind="student", person=student or self.stu1, by=self.admin_a)

    def issue_staff(self):
        return services.issue_card(school=self.a, kind="staff", person=self.profile, by=self.admin_a)

    def expire(self, card):
        IDCard.all_objects.filter(pk=card.pk).update(valid_until=self.today() - timedelta(days=1))


class ModelTests(CardBase):
    def test_exactly_one_person(self):
        with self.assertRaises(ValueError):
            IDCard.all_objects.create(
                school=self.a, kind="student", token="x", issued_on=self.today(),
                valid_until=self.today())

    def test_school_must_match(self):
        with self.assertRaises(ValueError):
            IDCard.all_objects.create(
                school=self.a, kind="student", student=self.stu_b, token="y",
                issued_on=self.today(), valid_until=self.today())

    def test_status_on(self):
        card = self.issue_student()
        self.assertEqual(card.status_on(self.today()), "valid")
        self.assertEqual(card.status_on(card.valid_until + timedelta(days=1)), "expired")
        card.revoked_at = card.created_at
        self.assertEqual(card.status_on(self.today()), "revoked")


class IssueTests(CardBase):
    def test_student_card_valid_for_one_year(self):
        card = self.issue_student()
        self.assertEqual(card.issued_on, self.today())
        self.assertEqual(card.valid_until, card.issued_on + timedelta(days=365))
        self.assertGreaterEqual(len(card.token), 40)
        self.assertEqual((card.kind, card.school_id, card.user_id), ("student", self.a.pk, None))

    def test_tokens_are_unique(self):
        self.assertNotEqual(self.issue_student().token, self.issue_student(self.stu2).token)

    def test_cannot_issue_twice(self):
        self.issue_student()
        with self.assertRaises(services.CardError):
            self.issue_student()
        self.assertEqual(IDCard.all_objects.count(), 1)

    def test_expired_card_is_renewed(self):
        old = self.issue_student()
        self.expire(old)
        new = self.issue_student()
        old.refresh_from_db()
        self.assertIsNotNone(old.revoked_at)
        self.assertEqual(old.revoked_reason, "Renewed after expiry")
        self.assertNotEqual(old.token, new.token)

    def test_only_enrolled_students(self):
        student_services.change_status(
            student=self.stu1, new_status="withdrawn", reason="x", user=None)
        with self.assertRaises(services.CardError):
            self.issue_student()

    def test_other_school_student_rejected(self):
        with self.assertRaises(services.CardError):
            self.issue_student(self.stu_b)

    def test_staff_card(self):
        card = self.issue_staff()
        self.assertEqual((card.kind, card.user_id, card.student_id),
                         ("staff", self.teacher_a.pk, None))

    def test_separated_staff_rejected(self):
        hr_services.separate_staff(
            self.profile, status="resigned", left_on=date(2025, 6, 15), reason="x", by=self.admin_a)
        with self.assertRaises(services.CardError):
            self.issue_staff()

    def test_invalid_kind(self):
        with self.assertRaises(services.CardError):
            services.issue_card(school=self.a, kind="robot", person=self.stu1, by=None)

    def test_issue_view_and_audit(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("idcards:issue"), {"kind": "student", "person_id": self.stu1.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(IDCard.all_objects.filter(student=self.stu1).count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="ID_CARD_ISSUED").exists())
        self.client.post(reverse("idcards:issue"), {"kind": "student", "person_id": self.stu1.pk})
        self.assertEqual(IDCard.all_objects.filter(student=self.stu1).count(), 1)

    def test_issue_view_staff(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("idcards:issue"), {"kind": "staff", "person_id": self.teacher_a.pk})
        self.assertEqual(IDCard.all_objects.filter(user=self.teacher_a).count(), 1)

    def test_issue_view_other_school_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("idcards:issue"), {"kind": "student", "person_id": self.stu_b.pk})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(IDCard.all_objects.count(), 0)

    def test_permissions(self):
        for user, code in ((self.teacher_a, 403), (self.accountant, 403), (self.principal, 200),
                           (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("idcards:list")).status_code, code)
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("idcards:issue"), {"kind": "student", "person_id": self.stu1.pk})
        self.assertEqual(resp.status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("idcards:list")).status_code, 302)


class RevokeReissueTests(CardBase):
    def test_revoke_needs_reason(self):
        card = self.issue_student()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("idcards:revoke", args=[card.pk]), {"reason": ""})
        card.refresh_from_db()
        self.assertIsNone(card.revoked_at)
        self.client.post(reverse("idcards:revoke", args=[card.pk]), {"reason": "Lost"})
        card.refresh_from_db()
        self.assertEqual(card.revoked_reason, "Lost")
        self.assertTrue(AuditLog.objects.filter(action="ID_CARD_REVOKED").exists())

    def test_double_revoke_rejected(self):
        card = self.issue_student()
        services.revoke_card(card, reason="a")
        with self.assertRaises(services.CardError):
            services.revoke_card(card, reason="b")

    def test_reissue_replaces_card(self):
        card = self.issue_student()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("idcards:reissue", args=[card.pk]), {"reason": "Damaged"})
        card.refresh_from_db()
        self.assertEqual(card.revoked_reason, "Damaged")
        self.assertEqual(IDCard.all_objects.filter(student=self.stu1, revoked_at__isnull=True).count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="ID_CARD_REISSUED").exists())

    def test_reissue_default_reason(self):
        card = self.issue_student()
        services.reissue_card(card, reason="", by=self.admin_a)
        card.refresh_from_db()
        self.assertEqual(card.revoked_reason, "Reissued")

    def test_failed_reissue_rolls_back_the_revoke(self):
        card = self.issue_student()
        student_services.change_status(
            student=self.stu1, new_status="withdrawn", reason="x", user=None)
        with self.assertRaises(services.CardError):
            services.reissue_card(card, reason="lost", by=self.admin_a)
        card.refresh_from_db()
        self.assertIsNone(card.revoked_at)

    def test_other_school_card_404_and_teacher_403(self):
        other = services.issue_card(school=self.b, kind="student", person=self.stu_b, by=self.admin_b)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("idcards:revoke", args=[other.pk]), {"reason": "x"})
        self.assertEqual(resp.status_code, 404)
        mine = self.issue_student()
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("idcards:revoke", args=[mine.pk]), {"reason": "x"})
        self.assertEqual(resp.status_code, 403)


class BulkTests(CardBase):
    def test_issue_missing_students(self):
        result = services.issue_missing(school=self.a, kind="student", by=self.admin_a)
        self.assertEqual((result["created"], result["already"], result["remaining"]), (2, 0, 0))
        again = services.issue_missing(school=self.a, kind="student", by=self.admin_a)
        self.assertEqual((again["created"], again["already"]), (0, 2))
        self.assertEqual(IDCard.all_objects.filter(school=self.b).count(), 0)

    def test_class_filter(self):
        result = services.issue_missing(
            school=self.a, kind="student", class_id=self.class1.pk, by=self.admin_a)
        self.assertEqual(result["created"], 1)
        self.assertTrue(IDCard.all_objects.filter(student=self.stu1).exists())
        self.assertFalse(IDCard.all_objects.filter(student=self.stu2).exists())

    def test_staff(self):
        result = services.issue_missing(school=self.a, kind="staff", by=self.admin_a)
        self.assertEqual(result["created"], 1)  # only teacher_a has a staff profile

    def test_limit_leaves_remainder(self):
        from unittest import mock
        with mock.patch("apps.idcards.services.MAX_BULK", 1):
            result = services.issue_missing(school=self.a, kind="student", by=self.admin_a)
        self.assertEqual((result["created"], result["remaining"]), (1, 1))

    def test_view(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("idcards:issue_missing"), {"kind": "student"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(IDCard.all_objects.filter(school=self.a).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="ID_CARDS_BULK_ISSUED").exists())

    def test_view_needs_manage(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.post(reverse("idcards:issue_missing"), {"kind": "student"}).status_code, 403)


class ListTests(CardBase):
    def test_rows_filters_and_scope(self):
        self.issue_student()
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("idcards:list"), {"kind": "student"})
        rows = {r["name"]: r for r in resp.context["rows"]}
        self.assertEqual(set(rows), {"Asha Pupil", "Ben Pupil"})
        self.assertEqual((rows["Asha Pupil"]["status"], rows["Ben Pupil"]["status"]), ("valid", "none"))
        resp = self.client.get(reverse("idcards:list"), {"kind": "student", "q": "Ben"})
        self.assertEqual([r["name"] for r in resp.context["rows"]], ["Ben Pupil"])
        resp = self.client.get(reverse("idcards:list"), {"kind": "student", "cls": self.class2.pk})
        self.assertEqual([r["name"] for r in resp.context["rows"]], ["Ben Pupil"])
        resp = self.client.get(reverse("idcards:list"), {"kind": "student", "cls": self.class_b.pk})
        self.assertEqual(len(resp.context["rows"]), 2)  # other school's class is ignored

    def test_staff_list_and_bad_kind(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("idcards:list"), {"kind": "staff"})
        self.assertEqual([r["name"] for r in resp.context["rows"]], ["teacher_a"])
        resp = self.client.get(reverse("idcards:list"), {"kind": "nonsense"})
        self.assertEqual(resp.context["kind"], "student")

    def test_expired_status_shown(self):
        card = self.issue_student()
        self.expire(card)
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("idcards:list"), {"kind": "student"})
        row = [r for r in resp.context["rows"] if r["name"] == "Asha Pupil"][0]
        self.assertEqual(row["status"], "expired")


class CardDataTests(CardBase):
    def test_student_card_data(self):
        card = IDCard.all_objects.select_related("student", "user").get(pk=self.issue_student().pk)
        data = services.build_cards(self.a, [card], "https://x.test")[0]
        rows = dict(data["rows"])
        self.assertEqual((data["title"], data["role_label"]), ("Asha Pupil", "STUDENT"))
        self.assertIn("Class 1-A", rows["Class"])
        self.assertIn("2026-27", rows["Class"])
        self.assertEqual((rows["Phone"], rows["Emergency"]), ("9111111111", "9222222222"))
        self.assertTrue(data["qr"].startswith("data:image/png;base64,"))

    def test_student_without_guardians(self):
        card = IDCard.all_objects.select_related("student", "user").get(pk=self.issue_student(self.stu2).pk)
        rows = dict(services.build_cards(self.a, [card], "https://x.test")[0]["rows"])
        self.assertEqual((rows["Phone"], rows["Emergency"]), ("-", "-"))

    def test_staff_card_data(self):
        StaffPersonal.all_objects.create(
            school=self.a, profile=self.profile, date_of_birth=date(1990, 1, 1), gender="M",
            emergency_phone="9333333333")
        card = IDCard.all_objects.select_related("student", "user").get(pk=self.issue_staff().pk)
        data = services.build_cards(self.a, [card], "https://x.test")[0]
        rows = dict(data["rows"])
        self.assertEqual(data["title"], "teacher_a")
        self.assertEqual((rows["Emp. code"], rows["Emergency"]), ("E1", "9333333333"))
        self.assertTrue(rows["Gender / Age"].startswith("Male / "))


class PrintTests(CardBase):
    def test_print_page(self):
        self.issue_student()
        self.client.force_login(self.principal)
        resp = self.client.get(reverse("idcards:print"), {"kind": "student"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Asha Pupil")
        self.assertContains(resp, "9111111111")
        self.assertEqual(len(resp.context["cards"]), 1)
        self.assertTrue(AuditLog.objects.filter(action="ID_CARDS_PRINTED").exists())

    def test_revoked_and_expired_cards_are_not_printed(self):
        c1, c2 = self.issue_student(), self.issue_student(self.stu2)
        services.revoke_card(c1, reason="x")
        self.expire(c2)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("idcards:print"), {"kind": "student"}).status_code, 302)

    def test_withdrawn_student_not_printed(self):
        self.issue_student()
        student_services.change_status(
            student=self.stu1, new_status="withdrawn", reason="x", user=None)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("idcards:print"), {"kind": "student"}).status_code, 302)

    def test_class_filter_and_limit(self):
        from unittest import mock
        self.issue_student()
        self.issue_student(self.stu2)
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("idcards:print"), {"kind": "student", "cls": self.class2.pk})
        self.assertEqual([c["title"] for c in resp.context["cards"]], ["Ben Pupil"])
        with mock.patch("apps.idcards.services.MAX_PRINT", 1):
            resp = self.client.get(reverse("idcards:print"), {"kind": "student"})
        self.assertEqual(len(resp.context["cards"]), 1)
        self.assertContains(resp, "Showing the first 1 of 2")

    def test_print_one(self):
        card = self.issue_student()
        self.client.force_login(self.principal)
        self.assertContains(self.client.get(reverse("idcards:print_one", args=[card.pk])), "Asha Pupil")
        services.revoke_card(card, reason="x")
        self.assertEqual(self.client.get(reverse("idcards:print_one", args=[card.pk])).status_code, 302)

    def test_print_permissions(self):
        card = self.issue_student()
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("idcards:print")).status_code, 403)
        self.assertEqual(self.client.get(reverse("idcards:print_one", args=[card.pk])).status_code, 403)

    def test_other_school_card_not_printable(self):
        other = services.issue_card(school=self.b, kind="student", person=self.stu_b, by=self.admin_b)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("idcards:print_one", args=[other.pk])).status_code, 404)


class VerifyTests(CardBase):
    def url(self, card):
        return reverse("idcards:verify", args=[card.token])

    def test_valid_student_public_page(self):
        card = self.issue_student()
        resp = self.client.get(self.url(card))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["state"], "valid")
        self.assertContains(resp, "Valid ID card")
        self.assertContains(resp, "Asha Pupil")
        self.assertContains(resp, "School A")
        self.assertContains(resp, "Class 1-A")
        for secret in ("9111111111", "9222222222"):
            self.assertNotContains(resp, secret)
        self.assertIn("no-store", resp["Cache-Control"])
        self.assertEqual(resp["Referrer-Policy"], "no-referrer")

    def test_valid_staff_public_page(self):
        card = self.issue_staff()
        resp = self.client.get(self.url(card))
        self.assertContains(resp, "teacher_a")
        self.assertContains(resp, "Valid ID card")

    def test_revoked_expired_and_inactive_show_no_details(self):
        c1 = self.issue_student()
        services.revoke_card(c1, reason="x")
        resp = self.client.get(self.url(c1))
        self.assertEqual(resp.context["state"], "revoked")
        self.assertNotContains(resp, "Asha")
        self.assertContains(resp, "not valid")

        c2 = self.issue_student(self.stu2)
        self.expire(c2)
        resp = self.client.get(self.url(c2))
        self.assertEqual(resp.context["state"], "expired")
        self.assertNotContains(resp, "Ben")

    def test_withdrawn_student_and_separated_staff_are_inactive(self):
        card = self.issue_student()
        student_services.change_status(
            student=self.stu1, new_status="withdrawn", reason="x", user=None)
        self.assertEqual(self.client.get(self.url(card)).context["state"], "inactive")
        staff_card = self.issue_staff()
        hr_services.separate_staff(
            self.profile, status="resigned", left_on=date(2025, 6, 15), reason="x", by=self.admin_a)
        self.assertEqual(self.client.get(self.url(staff_card)).context["state"], "inactive")

    def test_unknown_token(self):
        resp = self.client.get(reverse("idcards:verify", args=["nosuchtoken"]))
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "not recognised", status_code=404)

    def test_post_not_allowed(self):
        card = self.issue_student()
        self.assertEqual(self.client.post(self.url(card)).status_code, 405)

    def test_full_record_link_only_for_same_school_staff(self):
        card = self.issue_student()
        self.assertIsNone(self.client.get(self.url(card)).context["full_url"])
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.url(card)).context["full_url"],
                         reverse("students:detail", args=[self.stu1.pk]))
        self.client.force_login(self.admin_b)
        self.assertIsNone(self.client.get(self.url(card)).context["full_url"])

    def test_staff_card_link_needs_hr_permission(self):
        card = self.issue_staff()
        self.client.force_login(self.teacher_a)
        self.assertIsNone(self.client.get(self.url(card)).context["full_url"])
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(self.url(card)).context["full_url"],
                         reverse("hr:staff_detail", args=[self.teacher_a.pk]))


class PhotoTests(FileTestMixin, CardBase):
    def test_student_photo_public_only_while_valid(self):
        self.stu1.photo.save("p.png", ContentFile(png_bytes()), save=True)
        card = self.issue_student()
        resp = self.client.get(reverse("idcards:verify_photo", args=[card.token]))
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        self.assertIn("no-store", resp["Cache-Control"])
        resp.close()
        self.assertContains(self.client.get(reverse("idcards:verify", args=[card.token])),
                            reverse("idcards:verify_photo", args=[card.token]))
        services.revoke_card(card, reason="x")
        self.assertEqual(
            self.client.get(reverse("idcards:verify_photo", args=[card.token])).status_code, 404)

    def test_no_photo_and_unknown_token(self):
        card = self.issue_student()
        self.assertEqual(
            self.client.get(reverse("idcards:verify_photo", args=[card.token])).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("idcards:verify_photo", args=["nosuchtoken"])).status_code, 404)

    def test_staff_photo(self):
        self.profile.photo.save("p.png", ContentFile(png_bytes()), save=True)
        card = self.issue_staff()
        resp = self.client.get(reverse("idcards:verify_photo", args=[card.token]))
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/png"))
        resp.close()

    def test_internal_photo_view_needs_permission_and_scope(self):
        self.stu1.photo.save("p.png", ContentFile(png_bytes()), save=True)
        card = self.issue_student()
        url = reverse("idcards:photo", args=[card.pk])
        self.client.force_login(self.principal)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        resp.close()
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


class RoleTests(CardBase):
    def test_default_permissions(self):
        for perm in ("idcards.view", "idcards.manage"):
            self.assertTrue(self.principal.has_erp_perm(perm))
            self.assertFalse(self.teacher_a.has_erp_perm(perm))
            self.assertFalse(self.accountant.has_erp_perm(perm))