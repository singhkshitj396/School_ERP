import calendar
from datetime import date, datetime
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.attendance.models import StudentAttendanceMark
from apps.core import erp_testkit
from apps.exams.tests import ExamBase
from apps.fees import services as fee_services
from apps.fees.models import Invoice, InvoiceLine
from apps.fees.tests import FeeBase
from apps.hr.models import Holiday, StaffProfile
from apps.hr.tests import HRBase

from . import charts, widgets

D = Decimal


def titles(response):
    return [w["title"] for w in response.context["charts"]]


class ChartTests(SimpleTestCase):
    def test_bar_geometry(self):
        chart = charts.bar_chart([("A", 2), ("B", 4)])
        self.assertFalse(chart["empty"])
        self.assertEqual([b["h"] for b in chart["bars"]], ["90.0", "180.0"])
        self.assertEqual([b["display"] for b in chart["bars"]], ["2", "4"])

    def test_bar_empty_and_formatting(self):
        self.assertTrue(charts.bar_chart([])["empty"])
        self.assertTrue(charts.bar_chart([("A", 0), ("B", 0)])["empty"])
        self.assertEqual(charts.bar_chart([("A", 2.5)])["bars"][0]["display"], "2.50")
        long = charts.bar_chart([("A very long label", 1)])["bars"][0]
        self.assertEqual(long["short"], "A very l...")
        self.assertEqual(long["label"], "A very long label")

    def test_pie_slices(self):
        chart = charts.pie_chart([("a", 1), ("b", 3)])
        self.assertFalse(chart["full"])
        self.assertEqual([s["pct"] for s in chart["slices"]], ["25.0", "75.0"])
        for s in chart["slices"]:
            self.assertTrue(s["path"].startswith("M 100 100 L"))

    def test_pie_single_slice_is_full_circle_and_zeros_dropped(self):
        chart = charts.pie_chart([("a", 0), ("b", 5)])
        self.assertTrue(chart["full"])
        self.assertEqual(len(chart["slices"]), 1)

    def test_pie_empty_and_colors(self):
        self.assertTrue(charts.pie_chart([("a", 0)])["empty"])
        self.assertTrue(charts.pie_chart([])["empty"])
        chart = charts.pie_chart([("a", 1, "#111111"), ("b", 1)])
        self.assertEqual(chart["slices"][0]["color"], "#111111")
        self.assertEqual(chart["slices"][1]["color"], charts.PALETTE[1])


class StudentWidgetTests(HRBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.s1 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = erp_testkit.make_student(cls.a, cls.class2, cls.sec2, first="Ben", roll=1)
        cls.s3 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Cara", roll=2)
        cls.s_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def mark(self, student, day, status, school=None):
        return StudentAttendanceMark.all_objects.create(
            school=school or self.a, student=student, date=day, status=status, marked_by=self.admin_a)

    def test_period_range(self):
        today = att.local_today(self.a)
        self.assertEqual(widgets.period_range(self.a, "today"), (today, today))
        self.assertEqual(widgets.period_range(self.a, "month"), (today.replace(day=1), today))
        self.assertEqual(widgets.period_range(self.a, "year"), (date(today.year, 1, 1), today))
        self.assertEqual(widgets.period_range(self.a, "junk"), (today, today))

    def test_counts_and_scope(self):
        self.assertEqual(widgets.enrolled_count(self.a), 3)
        self.assertEqual(widgets.students_by_class(self.a), [("Class 1", 2), ("Class 2", 1)])
        self.assertEqual(widgets.students_by_class(self.b), [("B-Class", 1)])

    def test_attendance_latest_mark_wins(self):
        d4, d5 = date(2026, 5, 4), date(2026, 5, 5)
        self.mark(self.s1, d4, "absent")
        self.mark(self.s1, d4, "present")  # correction
        self.mark(self.s2, d4, "absent")
        self.mark(self.s3, d5, "late")
        self.mark(self.s_b, d4, "present", school=self.b)  # other school: never counted
        items = dict(widgets.student_attendance(self.a, d4, d5))
        self.assertEqual((items["Present"], items["Absent"], items["Late"], items["On leave"]), (1, 1, 1, 0))
        self.assertNotIn("Not marked", items)

    def test_attendance_unmarked_and_range(self):
        d4 = date(2026, 5, 4)
        self.mark(self.s1, d4, "present")
        self.mark(self.s2, d4, "absent")
        items = dict(widgets.student_attendance(self.a, d4, d4, include_unmarked=True))
        self.assertEqual(items["Not marked"], 1)
        outside = dict(widgets.student_attendance(self.a, date(2026, 5, 6), date(2026, 5, 7)))
        self.assertEqual(sum(outside.values()), 0)

    def test_admissions_by_year(self):
        self.assertEqual(widgets.admissions_by_year(self.a), [("2026", 3)])


class StaffWidgetTests(HRBase):
    def setUp(self):
        for user in (self.admin_a, self.accountant, self.principal):
            StaffProfile.all_objects.create(
                school=self.a, user=user, employee_code=f"X{user.pk}",
                joining_date=date(2025, 1, 1), track_attendance=False)
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(track_attendance=True)
        self.tz = att.school_tz(self.a)

    def punch(self, day, hour, kind):
        att.record_manual_punch(
            user=self.teacher_a, punch_type=kind, reason="t", recorded_by=self.admin_a,
            punched_at=datetime(2025, 6, day, hour, 0, tzinfo=self.tz))

    def week(self):
        return dict(widgets.staff_attendance(self.a, date(2025, 6, 2), date(2025, 6, 8)))

    def test_statuses_over_a_week(self):
        self.punch(2, 9, "IN"); self.punch(2, 17, "OUT")  # present
        self.punch(3, 9, "IN"); self.punch(3, 11, "OUT")  # half day
        self.punch(4, 9, "IN")                            # incomplete
        self.make_leave(self.teacher_a, self.casual, date(2025, 6, 5), date(2025, 6, 5), 1)
        result = self.week()
        self.assertEqual(
            (result["Present"], result["Half day"], result["Incomplete"], result["On leave"], result["Absent"]),
            (1, 1, 1, 1, 2))
        self.assertEqual(sum(result.values()), 6)  # Sunday 8 June is not counted

    def test_holiday_is_skipped(self):
        Holiday.all_objects.create(school=self.a, date=date(2025, 6, 6), name="H")
        self.assertEqual(sum(self.week().values()), 5)

    def test_not_tracked_staff_are_excluded(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(track_attendance=False)
        self.assertEqual(sum(self.week().values()), 0)

    def test_days_before_joining_are_skipped(self):
        StaffProfile.all_objects.filter(pk=self.profile.pk).update(joining_date=date(2025, 6, 5))
        self.assertEqual(sum(self.week().values()), 3)  # 5, 6 and 7 June


class FeeWidgetTests(FeeBase):
    def setUp(self):
        self.generate()
        self.inv1 = Invoice.all_objects.get(school=self.a, student=self.stu1)
        self.inv2 = Invoice.all_objects.get(school=self.a, student=self.stu2)

    def test_totals_split_and_scope(self):
        fee_services.record_payment(self.inv1, amount=D("500"), method="cash")
        fee_services.record_payment(self.inv2, amount=D("700"), method="online")
        stats = widgets.fee_stats(self.a, self.session_a)
        self.assertEqual((stats["billed"], stats["collected"], stats["pending"]),
                         (D("2400"), D("1200"), D("1200")))
        self.assertEqual((stats["online"], stats["offline"], stats["late_fees"]),
                         (D("700"), D("500"), D("0")))
        other = widgets.fee_stats(self.b, self.session_b)
        self.assertEqual((other["billed"], other["collected"]), (D("0"), D("0")))
        self.assertIsNone(widgets.fee_stats(self.a, None))

    def test_void_cancel_and_late_fee(self):
        payment = fee_services.record_payment(self.inv1, amount=D("500"), method="cash")
        fee_services.void_payment(payment, reason="x", user=self.admin_a)
        fee_services.cancel_invoice(self.inv2, reason="dup")
        InvoiceLine.all_objects.create(
            school=self.a, invoice=self.inv1, description="Late", amount=D("50"), is_late_fee=True)
        stats = widgets.fee_stats(self.a, self.session_a)
        self.assertEqual((stats["billed"], stats["collected"], stats["late_fees"]),
                         (D("1200"), D("0"), D("50")))

    def test_monthly_collection(self):
        fee_services.record_payment(self.inv1, amount=D("500"), method="cash")
        fee_services.record_payment(self.inv2, amount=D("700"), method="upi")
        today = att.local_today(self.a)
        months = widgets.monthly_collection(self.a, today)
        self.assertEqual(len(months), 12)
        self.assertEqual(months[-1], (f"{calendar.month_abbr[today.month]} {str(today.year)[2:]}", 1200.0))
        self.assertEqual(sum(v for _l, v in months[:-1]), 0)

    def test_accountant_sees_fee_charts_only(self):
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 200)
        names = titles(resp)
        for expected in ("Fee collection", "Online vs offline payments", "Monthly collection"):
            self.assertIn(expected, names)
        self.assertNotIn("Students by class", names)
        self.assertNotIn("Exam results", names)

    def test_teacher_sees_student_charts_not_fees(self):
        self.client.force_login(self.teacher_a)
        names = titles(self.client.get(reverse("dashboard:home")))
        self.assertIn("Students by class", names)
        self.assertIn("Student attendance", names)
        self.assertNotIn("Fee collection", names)
        self.assertNotIn("Staff attendance", names)

    def test_parent_gets_no_charts(self):
        parent = User.objects.create_user(
            "par", password="Pass@12345", school=self.a,
            role=Role.all_objects.get(school=self.a, code="parent"))
        self.client.force_login(parent)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["charts"], [])

    def test_admin_sees_everything_and_period_filter(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("dashboard:home"))
        for expected in ("Students by class", "Admissions per year", "Staff attendance", "Fee collection"):
            self.assertIn(expected, titles(resp))
        self.assertEqual(resp.context["period"], "today")
        self.assertEqual(self.client.get(reverse("dashboard:home"), {"period": "year"}).context["period"], "year")
        self.assertEqual(self.client.get(reverse("dashboard:home"), {"period": "zzz"}).context["period"], "today")

    def test_other_school_admin_sees_only_own_numbers(self):
        self.client.force_login(self.admin_b)
        resp = self.client.get(reverse("dashboard:home"))
        cards = dict(resp.context["cards"])
        self.assertEqual(cards["Enrolled students"], 1)
        self.assertEqual(cards["Fees billed"], "0.00")


class ExamWidgetTests(ExamBase):
    def setUp(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, 40)   # passes
        self.put(self.es_math, self.stu2, 80)
        self.put(self.es_eng, self.stu2, 10)   # fails English

    def test_stats(self):
        stats = widgets.exam_stats(self.a, self.exam)
        self.assertEqual(stats["totals"], {"pass": 1, "fail": 1, "pending": 0})
        self.assertEqual(stats["by_class"], [("Class 1", 50.0)])

    def test_pending_counts(self):
        from apps.exams.models import MarkEntry
        MarkEntry.all_objects.filter(student=self.stu2, exam_subject=self.es_eng).delete()
        self.assertEqual(widgets.exam_stats(self.a, self.exam)["totals"],
                         {"pass": 1, "fail": 0, "pending": 1})

    def test_dashboard_shows_exam_charts_and_ignores_foreign_exam(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertIn("Exam results", titles(resp))
        self.assertIn("Class-wise pass rate (%)", titles(resp))
        self.assertEqual(resp.context["selected_exam"], self.exam)
        resp = self.client.get(reverse("dashboard:home"), {"exam": self.exam_b.pk})
        self.assertEqual(resp.context["selected_exam"], self.exam)
        resp = self.client.get(reverse("dashboard:home"), {"exam": "abc"})
        self.assertEqual(resp.context["selected_exam"], self.exam)