from datetime import date, datetime
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.audit.models import AuditLog
from apps.core import erp_testkit

from . import services
from .models import Holiday, LeaveRequest, LeaveType, Payslip, StaffProfile

D = Decimal
PW = erp_testkit.PW


class HRBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = lambda school, code: Role.all_objects.get(school=school, code=code)
        cls.accountant = User.objects.create_user(
            "acc", "acc@example.com", PW, school=cls.a, role=role(cls.a, "accountant"))
        cls.principal = User.objects.create_user(
            "princ", "princ@example.com", PW, school=cls.a, role=role(cls.a, "principal"))
        cls.teacher_b = User.objects.create_user(
            "teacher_b", "tb@example.com", PW, school=cls.b, role=role(cls.b, "teacher"))
        cls.casual = LeaveType.all_objects.create(school=cls.a, name="Casual", days_per_year=12, is_paid=True)
        cls.unpaid = LeaveType.all_objects.create(school=cls.a, name="Unpaid", days_per_year=0, is_paid=False)
        cls.casual_b = LeaveType.all_objects.create(school=cls.b, name="Casual", days_per_year=12, is_paid=True)
        cls.profile = StaffProfile.all_objects.create(
            school=cls.a, user=cls.teacher_a, employee_code="E1", joining_date=date(2025, 1, 1),
            basic_salary=D("25000"), allowances=D("5000"), deductions=D("1000"),
            track_attendance=False)

    def apply(self, user=None, ltype=None, start=date(2025, 7, 7), end=date(2025, 7, 9), reason="Family"):
        return services.apply_leave(
            user=user or self.teacher_a, leave_type=ltype or self.casual,
            start_date=start, end_date=end, reason=reason)

    def make_leave(self, user, ltype, start, end, days, status="approved"):
        return LeaveRequest.all_objects.create(
            school=self.a, user=user, leave_type=ltype, start_date=start, end_date=end,
            days=days, reason="x", status=status)

    def slip(self):
        return Payslip.all_objects.get(user=self.teacher_a, year=2025, month=6)

    def generate(self):
        return services.generate_payslips(self.a, 2025, 6)


class LeaveServiceTests(HRBase):
    def test_days_exclude_sundays(self):
        self.assertEqual(self.apply(start=date(2025, 7, 4), end=date(2025, 7, 8)).days, 4)

    def test_days_exclude_holidays(self):
        Holiday.all_objects.create(school=self.a, date=date(2025, 7, 8), name="H")
        self.assertEqual(self.apply(start=date(2025, 7, 4), end=date(2025, 7, 8)).days, 3)

    def test_only_off_days_rejected(self):
        with self.assertRaises(services.HRError):
            self.apply(start=date(2025, 7, 6), end=date(2025, 7, 6))

    def test_invalid_input_rejected(self):
        with self.assertRaises(services.HRError):
            self.apply(start=date(2025, 7, 9), end=date(2025, 7, 7))
        with self.assertRaises(services.HRError):
            self.apply(reason="  ")
        with self.assertRaises(services.HRError):
            self.apply(start=date(2025, 1, 1), end=date(2025, 12, 31))

    def test_other_school_type_rejected(self):
        with self.assertRaises(services.HRError):
            self.apply(ltype=self.casual_b)

    def test_overlap_rejected_but_cancelled_does_not_block(self):
        first = self.apply()
        with self.assertRaises(services.HRError):
            self.apply(start=date(2025, 7, 9), end=date(2025, 7, 10))
        self.apply(start=date(2025, 7, 10), end=date(2025, 7, 10))
        services.cancel_leave(first, user=self.teacher_a)
        self.apply(start=date(2025, 7, 7), end=date(2025, 7, 7))

    def test_balance_enforced(self):
        small = LeaveType.all_objects.create(school=self.a, name="Small", days_per_year=3, is_paid=True)
        self.apply(ltype=small)  # 3 days
        with self.assertRaises(services.HRError):
            self.apply(ltype=small, start=date(2025, 7, 14), end=date(2025, 7, 14))

    def test_unlimited_type_has_no_cap(self):
        req = self.apply(ltype=self.unpaid, start=date(2025, 7, 7), end=date(2025, 7, 26))
        self.assertGreater(req.days, 12)

    def test_period_uses_session_else_calendar_year(self):
        self.assertEqual(services.leave_period(self.a, date(2026, 9, 1)),
                         (date(2026, 4, 1), date(2027, 3, 31)))
        self.assertEqual(services.leave_period(self.a, date(2025, 7, 1)),
                         (date(2025, 1, 1), date(2025, 12, 31)))

    def test_approve_and_reject_rules(self):
        req = self.apply()
        with self.assertRaises(services.HRError):
            services.decide_leave(req, approve=False, by=self.principal, note="")
        done = services.decide_leave(req, approve=True, by=self.principal)
        self.assertEqual((done.status, done.decided_by_id), ("approved", self.principal.pk))
        with self.assertRaises(services.HRError):
            services.decide_leave(req, approve=True, by=self.principal)

    def test_self_approval_blocked(self):
        req = self.apply(user=self.admin_a)
        with self.assertRaises(services.HRError):
            services.decide_leave(req, approve=True, by=self.admin_a)

    def test_balance_rechecked_at_approval(self):
        small = LeaveType.all_objects.create(school=self.a, name="Small", days_per_year=3, is_paid=True)
        self.make_leave(self.teacher_a, small, date(2025, 7, 7), date(2025, 7, 9), 3)
        pending = self.make_leave(self.teacher_a, small, date(2025, 7, 14), date(2025, 7, 15), 2, "pending")
        with self.assertRaises(services.HRError):
            services.decide_leave(pending, approve=True, by=self.principal)

    def test_cancel_rules(self):
        req = self.apply()
        with self.assertRaises(services.HRError):
            services.cancel_leave(req, user=self.admin_a)
        services.decide_leave(req, approve=True, by=self.principal)
        with self.assertRaises(services.HRError):
            services.cancel_leave(req, user=self.teacher_a)


class LeaveViewTests(HRBase):
    def post_apply(self, **extra):
        data = {"leave_type": self.casual.pk, "start_date": "2025-07-07",
                "end_date": "2025-07-09", "reason": "Family"}
        data.update(extra)
        return self.client.post(reverse("hr:leave_apply"), data)

    def test_teacher_applies(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.post_apply().status_code, 302)
        self.assertEqual(LeaveRequest.all_objects.get(user=self.teacher_a).days, 3)
        self.assertTrue(AuditLog.objects.filter(action="LEAVE_APPLIED").exists())

    def test_other_school_type_rejected(self):
        self.client.force_login(self.teacher_a)
        self.post_apply(leave_type=self.casual_b.pk)
        self.assertEqual(LeaveRequest.all_objects.count(), 0)

    def test_my_leave_page(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("hr:my_leave"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context["balances"]), 2)

    def test_parent_has_no_leave_access(self):
        role = Role.all_objects.get(school=self.a, code="parent")
        parent = User.objects.create_user("par", password=PW, school=self.a, role=role)
        self.client.force_login(parent)
        self.assertEqual(self.client.get(reverse("hr:my_leave")).status_code, 403)

    def test_approval_permissions(self):
        for user, code in ((self.teacher_a, 403), (self.accountant, 403),
                           (self.principal, 200), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("hr:leave_requests")).status_code, code)

    def test_principal_decides_and_audit(self):
        req = self.apply()
        self.client.force_login(self.principal)
        self.client.post(reverse("hr:leave_decide", args=[req.pk]), {"action": "approve", "note": ""})
        req.refresh_from_db()
        self.assertEqual(req.status, "approved")
        self.assertTrue(AuditLog.objects.filter(action="LEAVE_DECIDED").exists())

    def test_reject_without_note_changes_nothing(self):
        req = self.apply()
        self.client.force_login(self.principal)
        self.client.post(reverse("hr:leave_decide", args=[req.pk]), {"action": "reject", "note": ""})
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")

    def test_invalid_action(self):
        req = self.apply()
        self.client.force_login(self.principal)
        self.client.post(reverse("hr:leave_decide", args=[req.pk]), {"action": "delete"})
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")

    def test_list_scoped_and_other_school_404(self):
        other = LeaveRequest.all_objects.create(
            school=self.b, user=self.teacher_b, leave_type=self.casual_b,
            start_date=date(2025, 7, 7), end_date=date(2025, 7, 7), days=1, reason="B-ONLY-REASON")
        self.client.force_login(self.principal)
        self.assertNotContains(self.client.get(reverse("hr:leave_requests")), "B-ONLY-REASON")
        resp = self.client.post(reverse("hr:leave_decide", args=[other.pk]), {"action": "approve"})
        self.assertEqual(resp.status_code, 404)

    def test_cancel_view_only_own(self):
        req = self.apply()
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.post(reverse("hr:leave_cancel", args=[req.pk])).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.client.post(reverse("hr:leave_cancel", args=[req.pk]))
        req.refresh_from_db()
        self.assertEqual(req.status, "cancelled")


class MasterDataTests(HRBase):
    def test_holiday_create_duplicate_delete(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("hr:holiday_create"), {"date": "2025-08-15", "name": "Independence Day"})
        self.client.post(reverse("hr:holiday_create"), {"date": "2025-08-15", "name": "Again"})
        self.assertEqual(Holiday.all_objects.filter(school=self.a).count(), 1)
        h = Holiday.all_objects.get(school=self.a)
        self.client.post(reverse("hr:holiday_delete", args=[h.pk]))
        self.assertEqual(Holiday.all_objects.count(), 0)

    def test_principal_can_view_but_not_change_holidays(self):
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(reverse("hr:holidays")).status_code, 200)
        resp = self.client.post(reverse("hr:holiday_create"), {"date": "2025-08-15", "name": "X"})
        self.assertEqual(resp.status_code, 403)

    def test_teacher_cannot_open_master_data(self):
        self.client.force_login(self.teacher_a)
        for name in ("holidays", "leave_types", "staff_list"):
            self.assertEqual(self.client.get(reverse(f"hr:{name}")).status_code, 403)

    def test_leave_type_create_duplicate_and_delete_rules(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("hr:leave_type_create"), {"name": "Study", "days_per_year": "5", "is_paid": "on"})
        self.assertTrue(LeaveType.all_objects.filter(school=self.a, name="Study", is_paid=True).exists())
        self.client.post(reverse("hr:leave_type_create"), {"name": "study", "days_per_year": "5"})
        self.assertEqual(LeaveType.all_objects.filter(school=self.a, name__iexact="study").count(), 1)
        self.apply()
        self.client.post(reverse("hr:leave_type_delete", args=[self.casual.pk]))
        self.assertTrue(LeaveType.all_objects.filter(pk=self.casual.pk).exists())

    def test_cannot_delete_other_school_leave_type(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.post(reverse("hr:leave_type_delete", args=[self.casual_b.pk])).status_code, 404)


class ProfileTests(HRBase):
    def data(self, **extra):
        d = {"employee_code": "E2", "designation": "Clerk", "department": "Office",
             "joining_date": "2025-02-01", "basic_salary": "10000", "allowances": "0",
             "deductions": "0", "track_attendance": "on", "is_active": "on"}
        d.update(extra)
        return d

    def setUp(self):
        self.new_user = User.objects.create_user(
            "clerk", "clerk@example.com", PW, school=self.a,
            role=Role.all_objects.get(school=self.a, code="librarian"))

    def url(self, user):
        return reverse("hr:profile_edit", args=[user.pk])

    def test_create_and_update(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.post(self.url(self.new_user), self.data()).status_code, 302)
        p = StaffProfile.all_objects.get(user=self.new_user)
        self.assertEqual((p.school_id, p.employee_code), (self.a.pk, "E2"))
        self.client.post(self.url(self.new_user), self.data(designation="Head clerk"))
        self.assertEqual(StaffProfile.all_objects.get(user=self.new_user).designation, "Head clerk")
        self.assertTrue(AuditLog.objects.filter(action="STAFF_PROFILE_SAVED").exists())

    def test_duplicate_code_and_negative_salary_rejected(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.post(self.url(self.new_user), self.data(employee_code="e1")).status_code, 200)
        self.assertEqual(self.client.post(self.url(self.new_user), self.data(basic_salary="-5")).status_code, 200)
        self.assertFalse(StaffProfile.all_objects.filter(user=self.new_user).exists())

    def test_other_school_user_404_and_teacher_forbidden(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.url(self.admin_b)).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(self.url(self.new_user)).status_code, 403)

    def test_salary_visibility_in_staff_list(self):
        self.client.force_login(self.admin_a)
        self.assertContains(self.client.get(reverse("hr:staff_list")), "25000.00")
        self.client.force_login(self.principal)
        resp = self.client.get(reverse("hr:staff_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "25000.00")


class PayrollServiceTests(HRBase):
    def test_no_profiles_rejected(self):
        with self.assertRaises(services.HRError):
            services.generate_payslips(self.b, 2025, 6)

    def test_current_future_and_invalid_months_rejected(self):
        today = att.local_today(self.a)
        for year, month in ((today.year, today.month), (today.year + 1, 1), (2025, 13), (1999, 6)):
            with self.subTest(year=year, month=month):
                with self.assertRaises(services.HRError):
                    services.generate_payslips(self.a, year, month)

    def test_full_month_without_attendance_tracking(self):
        self.assertEqual(self.generate(), (1, 0, 0))
        s = self.slip()
        self.assertEqual((s.working_days, s.lop_days, s.net_pay), (25, D("0"), D("29000.00")))
        self.assertEqual(s.status, "draft")

    def test_holiday_reduces_working_days(self):
        Holiday.all_objects.create(school=self.a, date=date(2025, 6, 10), name="H")
        self.generate()
        self.assertEqual(self.slip().working_days, 24)

    def test_unpaid_leave_causes_lop(self):
        self.make_leave(self.teacher_a, self.unpaid, date(2025, 6, 2), date(2025, 6, 3), 2)
        self.generate()
        s = self.slip()
        self.assertEqual((s.lop_days, s.lop_deduction, s.net_pay), (D("2"), D("2400.00"), D("26600.00")))

    def test_paid_leave_has_no_lop(self):
        self.make_leave(self.teacher_a, self.casual, date(2025, 6, 2), date(2025, 6, 3), 2)
        self.generate()
        self.assertEqual(self.slip().net_pay, D("29000.00"))

    def test_pending_leave_ignored(self):
        self.make_leave(self.teacher_a, self.unpaid, date(2025, 6, 2), date(2025, 6, 3), 2, "pending")
        self.generate()
        self.assertEqual(self.slip().lop_days, D("0"))

    def test_attendance_tracking_present_half_and_incomplete(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(
            track_attendance=True, deductions=D("0"))
        tz = att.school_tz(self.a)

        def punch(day, hour, kind):
            att.record_manual_punch(
                user=self.teacher_a, punch_type=kind, reason="test", recorded_by=self.admin_a,
                punched_at=datetime(2025, 6, day, hour, 0, tzinfo=tz))

        punch(2, 9, "IN"); punch(2, 17, "OUT")   # full day
        punch(3, 9, "IN"); punch(3, 11, "OUT")   # 2 hours: half day
        punch(4, 9, "IN")                        # incomplete
        self.generate()
        s = self.slip()
        self.assertEqual((s.paid_days, s.lop_days, s.incomplete_days), (D("1.5"), D("23.5"), 1))
        self.assertEqual((s.lop_deduction, s.net_pay), (D("28200.00"), D("1800.00")))

    def test_mid_month_joiner(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(joining_date=date(2025, 6, 16))
        self.generate()
        self.assertEqual(self.slip().working_days, 13)

    def test_joined_after_month_has_no_payslip(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(joining_date=date(2025, 7, 1))
        with self.assertRaises(services.HRError):
            self.generate()

    def test_inactive_user_and_profile_excluded(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(is_active=False)
        with self.assertRaises(services.HRError):
            self.generate()

    def test_net_pay_never_negative(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(deductions=D("99999"))
        self.generate()
        self.assertEqual(self.slip().net_pay, D("0.00"))

    def test_regenerate_refreshes_draft(self):
        self.generate()
        Holiday.all_objects.create(school=self.a, date=date(2025, 6, 10), name="H")
        self.assertEqual(self.generate(), (0, 1, 0))
        self.assertEqual(self.slip().working_days, 24)
        self.assertEqual(Payslip.all_objects.count(), 1)

    def test_finalize_locks_against_regeneration(self):
        self.generate()
        self.assertEqual(services.finalize_payslips(self.a, 2025, 6), 1)
        Holiday.all_objects.create(school=self.a, date=date(2025, 6, 10), name="H")
        self.assertEqual(self.generate(), (0, 0, 1))
        self.assertEqual(self.slip().working_days, 25)
        with self.assertRaises(services.HRError):
            services.finalize_payslips(self.a, 2025, 6)

    def test_payment_flow_and_locks(self):
        self.generate()
        s = self.slip()
        with self.assertRaises(services.HRError):
            services.mark_paid(s, paid_on=None)
        services.finalize_payslips(self.a, 2025, 6)
        s = self.slip()
        with self.assertRaises(ValueError):
            s.net_pay = D("1")
            s.save()
        with self.assertRaises(ValueError):
            self.slip().delete()
        with self.assertRaises(services.HRError):
            services.mark_paid(self.slip(), paid_on=date(2999, 1, 1))
        paid = services.mark_paid(self.slip(), paid_on=None, reference="NEFT1")
        self.assertEqual((paid.status, paid.payment_ref), ("paid", "NEFT1"))
        with self.assertRaises(ValueError):
            p = self.slip()
            p.payment_ref = "other"
            p.save()
        with self.assertRaises(services.HRError):
            services.mark_paid(self.slip(), paid_on=None)

    def test_draft_can_be_deleted(self):
        self.generate()
        self.slip().delete()
        self.assertEqual(Payslip.all_objects.count(), 0)


class PayrollViewTests(HRBase):
    def post(self, name, **data):
        data.setdefault("year", 2025)
        data.setdefault("month", 6)
        return self.client.post(reverse(f"hr:{name}"), data)

    def test_accountant_runs_the_flow(self):
        self.client.force_login(self.accountant)
        self.assertEqual(self.post("payroll_generate").status_code, 302)
        s = self.slip()
        self.assertEqual(s.status, "draft")
        self.post("payroll_finalize")
        s = self.slip()
        self.assertEqual(s.status, "final")
        self.client.post(reverse("hr:payslip_pay", args=[s.pk]), {"paid_on": "", "reference": "R1"})
        self.assertEqual(self.slip().status, "paid")
        for action in ("PAYROLL_GENERATED", "PAYROLL_FINALIZED", "PAYSLIP_PAID"):
            self.assertTrue(AuditLog.objects.filter(action=action).exists())

    def test_payroll_pages_need_payroll_permission(self):
        self.generate()
        s = self.slip()
        for user in (self.teacher_a, self.principal):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("hr:payroll")).status_code, 403)
                self.assertEqual(self.post("payroll_generate").status_code, 403)
                self.assertEqual(self.client.get(reverse("hr:payslip_detail", args=[s.pk])).status_code, 403)

    def test_list_and_detail_scoped(self):
        self.generate()
        s = self.slip()
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(reverse("hr:payslip_detail", args=[s.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("hr:payroll"), {"year": 2025, "month": 6}).context["slips"], [])

    def test_invalid_month_values_fall_back(self):
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("hr:payroll"), {"year": "abc", "month": "99"})
        self.assertEqual(resp.status_code, 200)

    def test_staff_sees_only_own_finalized_payslips(self):
        StaffProfile.all_objects.create(
            school=self.a, user=self.admin_a, employee_code="E9", joining_date=date(2025, 1, 1),
            basic_salary=D("40000"), track_attendance=False)
        self.generate()
        mine = self.slip()
        theirs = Payslip.all_objects.get(user=self.admin_a)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("hr:my_payslip", args=[mine.pk])).status_code, 404)  # draft
        services.finalize_payslips(self.a, 2025, 6)
        self.assertEqual(self.client.get(reverse("hr:my_payslip", args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("hr:my_payslip", args=[theirs.pk])).status_code, 404)
        listing = self.client.get(reverse("hr:my_payslips"))
        self.assertEqual([s.pk for s in listing.context["slips"]], [mine.pk])