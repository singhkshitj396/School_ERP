from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.hr.tests_staff import FileTestMixin, png_bytes


class SettingsBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.librarian = User.objects.create_user(
            "lib", "lib@example.com", erp_testkit.PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="librarian"))
        cls.principal = User.objects.create_user(
            "pr", "pr@example.com", erp_testkit.PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))

    def data(self, **extra):
        values = {"app_name": "Greenfield", "address": "1 Main Road", "city": "Varanasi", "state": "UP",
                  "pincode": "221001", "phone": "9876543210", "email": "office@example.com",
                  "timezone": "Asia/Kolkata", "primary_color": "#1d4ed8", "default_theme": "royal-blue"}
        values.update(extra)
        return values


class HubTests(SettingsBase):
    def test_links_follow_permissions(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("schoolsettings:hub"))
        titles = {t for t, _links in resp.context["sections"]}
        self.assertTrue({"School", "Academics", "Fees", "HR and payroll", "Library"} <= titles)
        self.assertContains(resp, reverse("hr:payroll_settings"))
        self.client.force_login(self.librarian)
        resp = self.client.get(reverse("schoolsettings:hub"))
        self.assertContains(resp, reverse("library:settings"))
        self.assertNotContains(resp, reverse("hr:payroll_settings"))
        self.assertNotContains(resp, reverse("schoolsettings:profile"))

    def test_without_any_settings_permission_or_login(self):
        for user in (self.teacher_a, self.principal):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("schoolsettings:hub")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("schoolsettings:hub")).status_code, 302)


class ProfileTests(FileTestMixin, SettingsBase):
    def test_edit_saves_allowed_fields_only(self):
        self.client.force_login(self.admin_a)
        name, code, plan = self.a.name, self.a.code, self.a.plan_id
        resp = self.client.post(reverse("schoolsettings:profile"),
                                self.data(name="Hacked", code="hacked", plan=999))
        self.assertEqual(resp.status_code, 302)
        self.a.refresh_from_db()
        self.assertEqual((self.a.app_name, self.a.city, self.a.primary_color), ("Greenfield", "Varanasi", "#1d4ed8"))
        self.assertEqual((self.a.name, self.a.code, self.a.plan_id), (name, code, plan))
        entry = AuditLog.objects.get(action="SCHOOL_PROFILE_CHANGED")
        self.assertIn("city", entry.metadata["fields"])

    def test_invalid_values_change_nothing(self):
        self.client.force_login(self.admin_a)
        for extra in ({"primary_color": "blue"}, {"timezone": "Mars/Base"}, {"email": "nope"}):
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post(reverse("schoolsettings:profile"), self.data(**extra)).status_code, 200)
        self.a.refresh_from_db()
        self.assertNotEqual(self.a.app_name, "Greenfield")

    def test_logo_upload_and_rejection(self):
        self.client.force_login(self.admin_a)
        good = SimpleUploadedFile("logo.png", png_bytes(), content_type="image/png")
        self.assertEqual(self.client.post(reverse("schoolsettings:profile"), self.data(logo=good)).status_code, 302)
        self.a.refresh_from_db()
        self.assertTrue(self.a.logo.name.startswith("school_logos/"))
        fake = SimpleUploadedFile("logo.png", b"this is not an image", content_type="image/png")
        self.assertEqual(self.client.post(reverse("schoolsettings:profile"), self.data(logo=fake)).status_code, 200)

    def test_permissions_and_scope(self):
        for user in (self.principal, self.librarian, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("schoolsettings:profile")).status_code, 403)
        self.client.force_login(self.admin_b)
        self.client.post(reverse("schoolsettings:profile"), self.data(app_name="B School"))
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.b.app_name, "B School")
        self.assertNotEqual(self.a.app_name, "B School")