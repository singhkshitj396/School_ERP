from datetime import date
from decimal import Decimal

from django.urls import reverse

from apps.audit.models import AuditLog

from . import services
from .models import LeaveRequest, Payslip, SalaryRevision, StaffProfile
from .tests import HRBase

D = Decimal
LR = LeaveRequest.Status


class PayBase(HRBase):
    def pay(self, **values):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(**values)

    def set_pay(self, **values):
        obj = services.get_payroll_settings(self.a)
        for key, value in values.items():
            setattr(obj, key, value)
        obj.save()

    def half_leave(self, ltype, day=date(2025, 6, 2)):
        return LeaveRequest.all_objects.create(
            school=self.a, user=self.teacher_a, leave_type=ltype, start_date=day, end_date=day,
            days=D("0.5"), reason="x", status="approved", is_half_day=True)


class WeeklyOffTests(PayBase):
    def test_defaults_and_parsing(self):
        self.assertEqual(services.weekly_offs(self.a), (6,))
        self.set_pay(weekly_off_days="5, 6, x, 9")
        self.assertEqual(services.weekly_offs(self.a), (5, 6))
        self.set_pay(weekly_off_days="")
        self.assertEqual(services.weekly_offs(self.a), ())
        self.assertEqual(services.weekly_offs(self.b), (6,))

    def test_payroll_and_leave_follow_the_setting(self):
        self.set_pay(weekly_off_days="5,6")
        self.generate()
        self.assertEqual(self.slip().working_days, 21)         # June 2025: 4 Saturdays + 5 Sundays off
        with self.assertRaises(services.HRError):
            self.apply(start=date(2025, 7, 5), end=date(2025, 7, 5))   # a Saturday
        self.set_pay(weekly_off_days="")
        self.assertEqual(self.apply(start=date(2025, 7, 4), end=date(2025, 7, 8)).days, 5)


class ComponentTests(PayBase):
    def test_components_on_the_payslip(self):
        self.pay(hra=D("5000"), da=D("2000"), ta=D("1000"))
        self.generate()
        s = self.slip()
        self.assertEqual((s.hra, s.da, s.ta, s.gross, s.net_pay),
                         (D("5000.00"), D("2000.00"), D("1000.00"), D("38000.00"), D("37000.00")))

    def test_tds_and_professional_tax(self):
        self.pay(tds=D("500"), professional_tax=D("200"))
        self.generate()
        s = self.slip()
        self.assertEqual((s.tds, s.professional_tax, s.net_pay), (D("500.00"), D("200.00"), D("28300.00")))

    def test_profile_form_keeps_new_fields_optional(self):
        self.client.force_login(self.admin_a)
        url = reverse("hr:profile_edit", args=[self.teacher_a.pk])
        base = {"employee_code": "E1", "designation": "", "department": "", "joining_date": "2025-01-01",
                "basic_salary": "25000", "allowances": "5000", "deductions": "1000", "track_attendance": "on"}
        self.assertEqual(self.client.post(url, base).status_code, 302)
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.hra, self.profile.pf_applicable), (D("0.00"), False))
        self.assertEqual(self.client.post(url, dict(base, hra="5000", pf_applicable="on")).status_code, 302)
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.hra, self.profile.pf_applicable), (D("5000.00"), True))


class StatutoryTests(PayBase):
    def test_pf_with_ceiling_without_it_and_when_off(self):
        self.pay(da=D("2000"))
        self.generate()
        self.assertEqual((self.slip().pf_employee, self.slip().net_pay), (D("0.00"), D("31000.00")))
        self.pay(pf_applicable=True)
        self.generate()
        s = self.slip()   # wage 27000 capped at 25000
        self.assertEqual((s.pf_employee, s.employer_pf, s.net_pay), (D("3000.00"), D("3000.00"), D("28000.00")))
        self.set_pay(pf_use_ceiling=False)
        self.generate()
        self.assertEqual((self.slip().pf_employee, self.slip().net_pay), (D("3240.00"), D("27760.00")))

    def test_pf_uses_earned_wage_after_loss_of_pay(self):
        self.pay(da=D("2000"), pf_applicable=True)
        self.make_leave(self.teacher_a, self.unpaid, date(2025, 6, 2), date(2025, 6, 3), 2)
        self.generate()
        s = self.slip()   # wage 27000 - 2160 = 24840 -> 2980.80 -> 2981
        self.assertEqual((s.lop_deduction, s.pf_employee, s.net_pay),
                         (D("2560.00"), D("2981.00"), D("25459.00")))

    def test_esi_rounds_up_and_respects_the_limit(self):
        self.pay(basic_salary=D("12000"), allowances=D("3000"), deductions=D("0"), esi_applicable=True)
        self.generate()
        s = self.slip()
        self.assertEqual((s.esi_employee, s.employer_esi, s.net_pay), (D("113.00"), D("488.00"), D("14887.00")))
        self.pay(basic_salary=D("22000"), allowances=D("0"))
        self.generate()
        self.assertEqual((self.slip().esi_employee, self.slip().net_pay), (D("0.00"), D("22000.00")))

    def test_rates_come_from_the_settings(self):
        self.pay(da=D("2000"), pf_applicable=True)
        self.set_pay(pf_wage_ceiling=D("10000"), pf_rate=D("10"))
        self.generate()
        self.assertEqual(self.slip().pf_employee, D("1000.00"))


class HalfDayLeaveTests(PayBase):
    def test_unpaid_half_day_costs_half_a_day(self):
        self.half_leave(self.unpaid)
        self.generate()
        s = self.slip()
        self.assertEqual((s.lop_days, s.lop_deduction, s.net_pay), (D("0.5"), D("600.00"), D("28400.00")))

    def test_paid_half_day_has_no_loss(self):
        self.half_leave(self.casual)
        self.generate()
        self.assertEqual((self.slip().lop_days, self.slip().net_pay), (D("0"), D("29000.00")))

    def test_apply_rules_and_balance(self):
        req = services.apply_leave(user=self.teacher_a, leave_type=self.casual, start_date=date(2025, 7, 7),
                                   end_date=date(2025, 7, 7), reason="Dentist", half_day=True)
        self.assertEqual((req.days, req.is_half_day), (D("0.5"), True))
        self.assertEqual(services.leave_remaining(self.teacher_a, self.casual, date(2025, 7, 7),
                                                  [LR.PENDING, LR.APPROVED]), D("11.5"))
        bad = [dict(start_date=date(2025, 7, 7), end_date=date(2025, 7, 7)),      # same day again
               dict(start_date=date(2025, 7, 8), end_date=date(2025, 7, 9)),      # two dates
               dict(start_date=date(2025, 7, 6), end_date=date(2025, 7, 6))]      # Sunday
        for kwargs in bad:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(services.HRError):
                    services.apply_leave(user=self.teacher_a, leave_type=self.casual, reason="x",
                                         half_day=True, **kwargs)

    def test_apply_view(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("hr:leave_apply"), {
            "leave_type": self.casual.pk, "start_date": "2025-07-07", "end_date": "2025-07-07",
            "reason": "Dentist", "half_day": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LeaveRequest.all_objects.get().days, D("0.5"))
        self.assertEqual(self.client.get(reverse("hr:my_leave")).status_code, 200)


class SalaryRevisionTests(PayBase):
    def revise(self, day, basic="30000", **extra):
        values = dict(basic_salary=D(basic), hra=D("0"), da=D("0"), ta=D("0"), allowances=D("5000"),
                      deductions=D("1000"), tds=D("0"), professional_tax=D("0"))
        values.update(extra)
        return SalaryRevision.all_objects.create(school=self.a, user=self.teacher_a, effective_from=day, **values)

    def test_mid_month_change_is_split_by_working_days(self):
        self.revise(date(2025, 6, 16))     # 12 working days at 25000, 13 at 30000
        self.generate()
        s = self.slip()
        self.assertEqual((s.basic, s.gross, s.net_pay), (D("27600.00"), D("32600.00"), D("31600.00")))

    def test_earlier_and_later_months(self):
        self.revise(date(2025, 7, 1))
        self.generate()
        self.assertEqual(self.slip().basic, D("25000.00"))
        services.generate_payslips(self.a, 2025, 7)
        self.assertEqual(Payslip.all_objects.get(year=2025, month=7).basic, D("30000.00"))

    def test_structure_lookup(self):
        self.revise(date(2025, 6, 16))
        self.assertEqual(services.salary_structure_on(self.teacher_a, date(2025, 6, 15))["basic_salary"], D("25000"))
        self.assertEqual(services.salary_structure_on(self.teacher_a, date(2025, 6, 16))["basic_salary"], D("30000"))

    def test_views_and_permissions(self):
        url = reverse("hr:salary_changes", args=[self.teacher_a.pk])
        data = {"effective_from": "2025-06-16", "basic_salary": "30000", "hra": "0", "da": "0", "ta": "0",
                "allowances": "5000", "deductions": "1000", "tds": "0", "professional_tax": "0", "note": "Raise"}
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        rev = SalaryRevision.all_objects.get()
        self.assertEqual((rev.created_by_id, rev.note), (self.accountant.pk, "Raise"))
        self.assertTrue(AuditLog.objects.filter(action="SALARY_CHANGED").exists())
        self.assertEqual(self.client.post(url, data).status_code, 200)                    # same date again
        self.assertEqual(self.client.post(url, dict(data, effective_from="2024-12-31")).status_code, 200)
        self.assertEqual(SalaryRevision.all_objects.count(), 1)
        self.client.post(reverse("hr:salary_delete", args=[rev.pk]))
        self.assertEqual(SalaryRevision.all_objects.count(), 0)
        for user in (self.principal, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)


class SettingsAndSlipViewTests(PayBase):
    def test_settings_page(self):
        url = reverse("hr:payroll_settings")
        data = {"weekly_off": ["5", "6"], "pf_rate": "12", "employer_pf_rate": "12", "pf_use_ceiling": "on",
                "pf_wage_ceiling": "25000", "esi_rate": "0.75", "employer_esi_rate": "3.25",
                "esi_wage_ceiling": "21000"}
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(services.weekly_offs(self.a), (5, 6))
        self.assertTrue(AuditLog.objects.filter(action="PAYROLL_SETTINGS_CHANGED").exists())
        for bad in (dict(data, weekly_off=[str(i) for i in range(7)]), dict(data, pf_rate="150")):
            self.assertEqual(self.client.post(url, bad).status_code, 200)
        self.assertEqual(services.weekly_offs(self.a), (5, 6))
        for user in (self.principal, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_payslip_page_shows_statutory_lines(self):
        self.pay(da=D("2000"), pf_applicable=True)
        self.generate()
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("hr:payslip_detail", args=[self.slip().pk]))
        self.assertContains(resp, "Provident fund")
        self.assertContains(resp, "Employer contributions")