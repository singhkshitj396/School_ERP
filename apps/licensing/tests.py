import re
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.tenants.models import School, SubscriptionPlan

from . import services
from .models import License

PW = erp_testkit.PW
KEY = re.compile(r"ERP(-[A-HJ-NP-Z2-9]{4}){5}")


def today():
    return timezone.localdate()


class LicBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.pro = SubscriptionPlan.objects.create(name="Pro", code="pro", max_students=500, max_staff=50)
        cls.root = User.objects.create_superuser("root", "root@example.com", PW)

    def setUp(self):
        School.objects.filter(pk=self.a.pk).update(
            subscription_start=today() - timedelta(days=100), subscription_end=today() + timedelta(days=10))
        School.objects.filter(pk=self.b.pk).update(subscription_end=today() + timedelta(days=90))
        self.a.refresh_from_db()
        self.b.refresh_from_db()

    def make(self, **extra):
        fields = dict(plan=self.pro, duration_days=30)
        fields.update(extra)
        return services.generate_licenses(count=1, by=self.root, **fields)[0]

    def school(self, school=None):
        return School.objects.get(pk=(school or self.a).pk)


class GenerateTests(LicBase):
    def test_key_format_hashing_and_uniqueness(self):
        lic, raw = self.make()
        self.assertRegex(raw, r"^ERP(-[A-HJ-NP-Z2-9]{4}){5}$")
        self.assertEqual((lic.key_hash, lic.key_hint, lic.status), (services.hash_key(raw), raw[-4:], "unused"))
        self.assertNotIn(raw, lic.key_hash)
        self.assertEqual(services.hash_key(raw.lower().replace("-", " ")), lic.key_hash)
        keys = {r for _l, r in services.generate_licenses(plan=self.pro, duration_days=30, count=20, by=self.root)}
        self.assertEqual(len(keys), 20)
        self.assertTrue(AuditLog.objects.filter(action="LICENSE_GENERATED").exists())

    def test_validation(self):
        dead_plan = SubscriptionPlan.objects.create(name="Old", code="old", max_students=1, max_staff=1, is_active=False)
        School.objects.filter(pk=self.b.pk).update(is_active=False)
        yesterday = today() - timedelta(days=1)
        cases = [dict(duration_days=0), dict(duration_days=3651), dict(count=0), dict(count=201),
                 dict(plan=dead_plan), dict(school=self.school(self.b)), dict(redeem_by=yesterday)]
        for extra in cases:
            with self.subTest(extra=list(extra)):
                kwargs = dict(plan=self.pro, duration_days=30, count=1)
                kwargs.update(extra)
                with self.assertRaises(services.LicenseError):
                    services.generate_licenses(by=self.root, **kwargs)
        self.assertEqual(License.objects.count(), 0)

    def test_licenses_cannot_be_deleted(self):
        with self.assertRaises(ValueError):
            self.make()[0].delete()


class RedeemTests(LicBase):
    def redeem(self, raw, school=None):
        return services.redeem(raw, school or self.a, self.admin_a)

    def test_extends_a_running_subscription_and_changes_plan(self):
        lic, raw = self.make()
        before_start = self.a.subscription_start
        result = self.redeem(raw)
        school = self.school()
        self.assertEqual((school.subscription_end, school.subscription_start, school.plan_id),
                         (today() + timedelta(days=40), before_start, self.pro.pk))
        lic.refresh_from_db()
        self.assertEqual((lic.status, lic.redeemed_school_id, lic.redeemed_by_id, lic.period_end),
                         ("redeemed", self.a.pk, self.admin_a.pk, today() + timedelta(days=40)))
        self.assertEqual(lic.period_start, today() + timedelta(days=11))
        self.assertTrue(result["plan_changed"])
        self.assertTrue(AuditLog.objects.filter(action="LICENSE_REDEEMED", school=self.a).exists())

    def test_restarts_an_expired_subscription_from_today(self):
        School.objects.filter(pk=self.a.pk).update(subscription_end=today() - timedelta(days=5))
        self.a.refresh_from_db()
        _lic, raw = self.make()
        self.redeem(raw)
        school = self.school()
        self.assertEqual((school.subscription_start, school.subscription_end),
                         (today(), today() + timedelta(days=29)))

    def test_key_can_be_typed_loosely(self):
        for variant in (lambda k: k.lower(), lambda k: k.replace("-", ""), lambda k: k.replace("-", " "),
                        lambda k: k[4:], lambda k: "  " + k + " "):
            _lic, raw = self.make()
            with self.subTest(sample=variant(raw)):
                self.redeem(variant(raw))

    def test_refusals_leave_the_school_unchanged(self):
        used, used_raw = self.make()
        self.redeem(used_raw)
        revoked, revoked_raw = self.make()
        services.revoke_license(revoked, "x")
        late, late_raw = self.make(redeem_by=today() + timedelta(days=1))
        License.objects.filter(pk=late.pk).update(redeem_by=today() - timedelta(days=1))
        other, other_raw = self.make(school=self.school(self.b))
        _fresh, fresh_raw = self.make()
        end = self.school().subscription_end
        for label, raw in (("unknown", "ERP-AAAA-BBBB-CCCC-DDDD-EEEE"), ("short", "ERP-12"), ("blank", ""),
                           ("used", used_raw), ("revoked", revoked_raw), ("redeem_by passed", late_raw),
                           ("other school's key", other_raw)):
            with self.subTest(case=label):
                with self.assertRaises(services.LicenseError):
                    self.redeem(raw)
        School.objects.filter(pk=self.a.pk).update(is_active=False)
        with self.assertRaises(services.LicenseError):
            self.redeem(fresh_raw)
        School.objects.filter(pk=self.a.pk).update(is_active=True, subscription_end=None)
        with self.assertRaises(services.LicenseError):
            self.redeem(fresh_raw)
        School.objects.filter(pk=self.a.pk).update(subscription_end=end)
        self.assertEqual(License.objects.get(key_hash=services.hash_key(fresh_raw)).status, "unused")

    def test_a_key_tied_to_a_school_works_for_that_school(self):
        _lic, raw = self.make(school=self.school(self.a))
        self.redeem(raw)
        self.assertEqual(self.school().plan_id, self.pro.pk)

    def test_downgrade_warning(self):
        tiny = SubscriptionPlan.objects.create(name="Tiny", code="tiny", max_students=1, max_staff=1)
        for first, roll in (("X", 1), ("Y", 2)):
            erp_testkit.make_student(self.a, self.class1, self.sec1, first=first, roll=roll)
        _lic, raw = self.make(plan=tiny)
        result = self.redeem(raw)
        self.assertTrue(any("allows 1 students" in w for w in result["warnings"]))

    def test_revoke_rules(self):
        lic, raw = self.make()
        revoked = services.revoke_license(lic, "  ")
        self.assertEqual((revoked.status, revoked.revoked_reason), ("revoked", "Revoked"))
        with self.assertRaises(services.LicenseError):
            services.revoke_license(lic, "again")
        _lic2, raw2 = self.make()
        self.redeem(raw2)
        with self.assertRaises(services.LicenseError):
            services.revoke_license(License.objects.get(key_hash=services.hash_key(raw2)), "x")


@override_settings(LICENSE_GRACE_DAYS=7, LICENSE_ENFORCEMENT=True)
class StateTests(LicBase):
    def set_end(self, days):
        School.objects.filter(pk=self.a.pk).update(subscription_end=today() + timedelta(days=days))
        self.a.refresh_from_db()

    def test_states_banner_and_renewals(self):
        for days, state in ((10, "active"), (0, "active"), (-3, "grace"), (-8, "expired")):
            self.set_end(days)
            self.assertEqual(services.subscription_state(self.a)["state"], state, days)
        School.objects.filter(pk=self.a.pk).update(subscription_end=None)
        self.a.refresh_from_db()
        self.assertEqual(services.subscription_state(self.a)["state"], "unlimited")
        self.set_end(5)
        self.assertIn("ends in 5 day", services.renewal_banner(self.a))
        self.set_end(30)
        self.assertEqual(services.renewal_banner(self.a), "")
        self.set_end(-2)
        self.assertIn("expired 2 day", services.renewal_banner(self.a))
        self.set_end(20)
        due = services.renewals_due()
        self.assertEqual([s.pk for s in due], [self.a.pk])
        self.assertEqual(due[0].days_left, 20)
        self.assertEqual(services.stats(), {"unused": 0, "redeemed": 0, "revoked": 0})


class SuperuserViewTests(LicBase):
    def generate(self, **extra):
        data = {"plan": self.pro.pk, "duration_days": 30, "quantity": 1, "school": "", "redeem_by": "", "note": "Inv 12"}
        data.update(extra)
        return self.client.post(reverse("licensing:generate"), data)

    def test_generate_shows_keys_once_then_only_the_hint(self):
        self.client.force_login(self.root)
        resp = self.generate(quantity=3)
        self.assertEqual(len(resp.context["keys"]), 3)
        raw = resp.context["keys"][0][1]
        self.assertContains(resp, raw)
        self.assertIn("no-store", resp["Cache-Control"])
        listing = self.client.get(reverse("licensing:licenses"))
        self.assertNotContains(listing, raw)
        self.assertContains(listing, "ERP-...-" + raw[-4:])
        self.assertEqual(License.objects.count(), 3)

    def test_invalid_generate_and_filters(self):
        self.client.force_login(self.root)
        self.assertEqual(self.generate(duration_days=0).status_code, 200)
        self.assertEqual(self.generate(quantity=500).status_code, 200)
        self.assertEqual(License.objects.count(), 0)
        self.generate(quantity=2, school=self.b.pk, note="For B")
        hint = License.objects.first().key_hint
        names = lambda **p: len(self.client.get(reverse("licensing:licenses"), p).context["page"])
        self.assertEqual((names(), names(status="unused"), names(status="redeemed"), names(q="for b")), (2, 2, 0, 2))
        self.assertEqual(names(q=hint.lower()), 1)

    def test_revoke_view(self):
        lic, _raw = self.make()
        self.client.force_login(self.root)
        self.client.post(reverse("licensing:revoke", args=[lic.pk]), {"reason": "Refunded"})
        lic.refresh_from_db()
        self.assertEqual((lic.status, lic.revoked_reason), ("revoked", "Refunded"))

    def test_only_the_superuser_can_use_these_pages(self):
        lic, _raw = self.make()
        for user in (self.admin_a, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("licensing:licenses")).status_code, 403)
            self.assertEqual(self.generate().status_code, 403)
            self.assertEqual(self.client.post(reverse("licensing:revoke", args=[lic.pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("licensing:licenses")).status_code, 302)
        self.assertEqual(License.objects.count(), 1)

    def test_dashboard_for_the_platform_owner(self):
        self.make()
        self.client.force_login(self.root)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertTrue(resp.context["platform_view"])
        self.assertEqual(resp.context["license_stats"]["unused"], 1)
        self.assertEqual([s.pk for s in resp.context["renewals"]], [self.a.pk])
        self.assertContains(resp, reverse("licensing:licenses"))


class SchoolViewTests(LicBase):
    def test_page_access(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("licensing:license"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["info"]["state"], "active")
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("licensing:license")).status_code, 403)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(reverse("licensing:license")).status_code, 302)   # no school selected
        self.client.logout()
        self.assertEqual(self.client.get(reverse("licensing:license")).status_code, 302)

    def test_redeem_success_and_failure(self):
        _lic, raw = self.make()
        self.client.force_login(self.admin_a)
        bad = self.client.post(reverse("licensing:redeem"), {"key": "ERP-AAAA-BBBB-CCCC-DDDD-EEEE"})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "not recognised")
        good = self.client.post(reverse("licensing:redeem"), {"key": raw})
        self.assertRedirects(good, reverse("licensing:license"))
        self.assertEqual(self.school().subscription_end, today() + timedelta(days=40))
        page = self.client.get(reverse("licensing:license"))
        self.assertEqual(len(page.context["history"]), 1)
        again = self.client.post(reverse("licensing:redeem"), {"key": raw})
        self.assertContains(again, "already been used")
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.post(reverse("licensing:redeem"), {"key": raw}).status_code, 403)

    def test_dashboard_banner_and_hub_link(self):
        School.objects.filter(pk=self.a.pk).update(subscription_end=today() + timedelta(days=5))
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertIn("ends in 5 day", resp.context["renewal_banner"])
        self.assertContains(self.client.get(reverse("schoolsettings:hub")), reverse("licensing:license"))


@override_settings(LICENSE_ENFORCEMENT=True, LICENSE_GRACE_DAYS=7)
class EnforcementTests(LicBase):
    def expire(self, days):
        School.objects.filter(pk=self.a.pk).update(subscription_end=today() - timedelta(days=days))

    def test_blocked_after_the_grace_period(self):
        self.expire(8)
        self.client.force_login(self.admin_a)
        self.assertRedirects(self.client.get(reverse("dashboard:home")), reverse("licensing:license"))
        self.client.force_login(self.teacher_a)
        self.assertRedirects(self.client.get(reverse("dashboard:home")), reverse("licensing:expired"))
        self.assertEqual(self.client.post(reverse("hr:leave_apply"), {}).status_code, 403)
        self.assertEqual(self.client.get(reverse("licensing:expired")).status_code, 200)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("licensing:license")).status_code, 200)
        self.assertEqual(self.client.get(reverse("healthz")).status_code, 200)
        self.assertEqual(self.client.get(reverse("idcards:verify", args=["x" * 43])).status_code, 404)

    def test_grace_unlimited_and_other_schools_are_not_blocked(self):
        self.client.force_login(self.admin_a)
        self.expire(3)
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)
        School.objects.filter(pk=self.a.pk).update(subscription_end=None)
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)
        self.expire(30)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)

    def test_superuser_inside_the_school_is_never_blocked(self):
        self.expire(30)
        self.client.force_login(self.root)
        session = self.client.session
        session["active_school_id"] = self.a.pk
        session.save()
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)

    def test_redeeming_restores_access(self):
        self.expire(30)
        _lic, raw = self.make()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("licensing:redeem"), {"key": raw})
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_off_by_default(self):
        self.expire(60)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("dashboard:home")).status_code, 200)


class AdminPanelTests(LicBase):
    def add(self, **extra):
        data = {"plan": self.pro.pk, "duration_days": 30, "school": "", "redeem_by": "", "note": "Demo", "_save": "Save"}
        data.update(extra)
        return self.client.post(reverse("admin:licensing_license_add"), data, follow=True)

    def test_add_shows_the_key_once(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(reverse("admin:licensing_license_add")).status_code, 200)
        resp = self.add()
        raw = KEY.search(" ".join(str(m) for m in resp.context["messages"])).group(0)
        lic = License.objects.get()
        self.assertEqual((lic.key_hash, lic.created_by_id, lic.note), (services.hash_key(raw), self.root.pk, "Demo"))
        self.assertNotContains(self.client.get(reverse("admin:licensing_license_changelist")), raw)
        self.assertTrue(AuditLog.objects.filter(action="LICENSE_GENERATED").exists())

    def test_invalid_add_creates_nothing(self):
        self.client.force_login(self.root)
        self.assertEqual(self.add(duration_days=0).status_code, 200)
        self.assertEqual(License.objects.count(), 0)

    def test_change_only_the_note_and_revoke_action(self):
        lic, _raw = self.make()
        self.client.force_login(self.root)
        url = reverse("admin:licensing_license_change", args=[lic.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"note": "Updated", "_save": "Save", "duration_days": 999, "status": "redeemed"})
        lic.refresh_from_db()
        self.assertEqual((lic.note, lic.duration_days, lic.status), ("Updated", 30, "unused"))
        self.client.post(reverse("admin:licensing_license_changelist"),
                         {"action": "revoke_selected", "_selected_action": [lic.pk], "index": 0}, follow=True)
        lic.refresh_from_db()
        self.assertEqual(lic.status, "revoked")
        self.assertEqual(self.client.get(reverse("admin:licensing_license_delete", args=[lic.pk])).status_code, 403)

    def test_other_users_cannot_open_the_admin_pages(self):
        self.client.force_login(self.admin_a)
        self.assertNotEqual(self.client.get(reverse("admin:licensing_license_changelist")).status_code, 200)
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse("admin:licensing_license_add")).status_code, 200)