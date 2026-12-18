from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog

from . import services
from .models import StaffPersonal
from .tests import HRBase, PW


class StaffRevealTests(HRBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.hr = User.objects.create_user(
            "hrm", "hr@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="hr_manager"))

    def setUp(self):
        personal = StaffPersonal(school=self.a, profile=self.profile)
        services.apply_secrets(personal, aadhaar="234567890123", pan="ABCDE1234F",
                               account="123456789012")
        personal.save()

    def reveal(self, which, password=PW):
        return self.client.post(
            reverse("hr:staff_reveal", args=[self.teacher_a.pk, which]), {"password": password})

    def test_hr_principal_admin_can_reveal(self):
        for user in (self.hr, self.principal, self.admin_a):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertContains(self.reveal("aadhaar"), "2345 6789 0123")
                self.assertContains(self.reveal("pan"), "ABCDE1234F")
                self.assertContains(self.reveal("account"), "123456789012")
        self.assertTrue(AuditLog.objects.filter(action="ID_REVEALED").exists())
        self.assertFalse(AuditLog.objects.filter(message__contains="123456789012").exists())

    def test_wrong_password(self):
        self.client.force_login(self.hr)
        self.assertEqual(self.reveal("aadhaar", password="nope").status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action="ID_REVEAL_DENIED").exists())

    def test_others_forbidden(self):
        for user in (self.teacher_a, self.accountant):
            self.client.force_login(user)
            self.assertEqual(self.reveal("aadhaar").status_code, 403)

    def test_other_school_and_bad_field(self):
        self.client.force_login(self.admin_b)
        self.assertEqual(self.reveal("aadhaar").status_code, 404)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.reveal("passport").status_code, 404)

    def test_get_not_allowed(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("hr:staff_reveal", args=[self.teacher_a.pk, "pan"]))
        self.assertEqual(resp.status_code, 405)