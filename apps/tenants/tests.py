from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.tenancy import school_context, unscoped_context

from .models import AcademicSession, School, SubscriptionPlan


def make_session(school, name="2026-27", current=True):
    return AcademicSession.all_objects.create(
        school=school, name=name,
        start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=current,
    )


class BaseTenantTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan = SubscriptionPlan.objects.create(
            name="Basic", code="basic", max_students=100, max_staff=10
        )
        cls.a = School.objects.create(name="School A", code="a", plan=cls.plan)
        cls.b = School.objects.create(name="School B", code="b", plan=cls.plan)
        make_session(cls.a)
        make_session(cls.b)


class TenantIsolationTests(BaseTenantTest):
    def test_scoped_query_returns_only_own_school(self):
        with school_context(self.a):
            rows = list(AcademicSession.objects.all())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].school_id, self.a.id)

    def test_school_a_cannot_see_school_b(self):
        with school_context(self.a):
            self.assertFalse(AcademicSession.objects.filter(school=self.b).exists())

    def test_unscoped_sees_all(self):
        with unscoped_context():
            self.assertEqual(AcademicSession.objects.count(), 2)

    def test_scoped_without_school_sees_nothing(self):
        with school_context(None):
            self.assertEqual(AcademicSession.objects.count(), 0)

    def test_save_assigns_current_school(self):
        with school_context(self.a):
            s = AcademicSession.objects.create(
                name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31)
            )
        self.assertEqual(s.school_id, self.a.id)

    def test_save_without_school_raises(self):
        with school_context(None):
            with self.assertRaises(ValueError):
                AcademicSession.objects.create(
                    name="X", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31)
                )

    def test_only_one_current_session_per_school(self):
        new = make_session(self.a, name="2027-28", current=True)
        with unscoped_context():
            current = AcademicSession.objects.filter(school=self.a, is_current=True)
            self.assertEqual(current.count(), 1)
            self.assertEqual(current.first().pk, new.pk)
            # School B untouched
            self.assertTrue(AcademicSession.objects.filter(school=self.b, is_current=True).exists())

    def test_session_end_before_start_invalid(self):
        s = AcademicSession(school=self.a, name="bad",
                            start_date=date(2027, 1, 1), end_date=date(2026, 1, 1))
        with self.assertRaises(ValidationError):
            s.full_clean(exclude=["school"])


class SchoolModelTests(BaseTenantTest):
    def test_subscription_validity(self):
        self.a.subscription_end = timezone.localdate() - timedelta(days=1)
        self.assertFalse(self.a.is_subscription_valid)
        self.a.subscription_end = timezone.localdate() + timedelta(days=1)
        self.assertTrue(self.a.is_subscription_valid)
        self.a.is_active = False
        self.assertFalse(self.a.is_subscription_valid)

    def test_invalid_timezone_rejected(self):
        self.a.timezone = "Mars/Olympus"
        with self.assertRaises(ValidationError):
            self.a.full_clean(exclude=["plan"])

    def test_empty_phone_stored_as_null(self):
        u1 = User.objects.create_user("u1", password="Pass@12345", phone="")
        u2 = User.objects.create_user("u2", password="Pass@12345", phone="")
        self.assertIsNone(u1.phone)
        self.assertIsNone(u2.phone)


class DashboardViewTests(BaseTenantTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user_a = User.objects.create_user("admin_a", password="Pass@12345", school=cls.a)
        cls.user_orphan = User.objects.create_user("orphan", password="Pass@12345")
        cls.superuser = User.objects.create_superuser("root", "r@example.com", "Pass@12345")

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    def test_school_admin_sees_only_own_school(self):
        self.client.force_login(self.user_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "School A")
        self.assertNotContains(resp, "School B")

    def test_user_without_school_gets_message(self):
        self.client.force_login(self.user_orphan)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertContains(resp, "not linked to an active school")

    def test_superuser_platform_view_lists_all(self):
        self.client.force_login(self.superuser)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertContains(resp, "School A")
        self.assertContains(resp, "School B")

    def test_superuser_can_switch_school(self):
        self.client.force_login(self.superuser)
        self.client.post(reverse("dashboard:switch_school"), {"school_id": self.b.pk})
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.context["current_school"], self.b)
        self.assertFalse(resp.context["platform_view"])

    def test_normal_user_cannot_switch_school(self):
        self.client.force_login(self.user_a)
        resp = self.client.post(reverse("dashboard:switch_school"), {"school_id": self.b.pk})
        self.assertEqual(resp.status_code, 403)

    def test_inactive_school_user_sees_no_school(self):
        self.a.is_active = False
        self.a.save()
        self.client.force_login(self.user_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertContains(resp, "not linked to an active school")