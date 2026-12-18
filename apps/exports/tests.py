import csv
import io
import unittest
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.fees import services as fee_services
from apps.fees.models import FeeHead, FeeStructure, Invoice
from apps.hr import services as hr_services
from apps.hr.tests import HRBase
from apps.students import services as student_services
from apps.students.models import Student

from . import services

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None

PW = erp_testkit.PW
make_student = erp_testkit.make_student


def parse(response):
    text = response.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0], rows[1:]


class SafeCellTests(unittest.TestCase):
    def test_formula_prefixes_are_neutralised(self):
        for value in ("=1+1", "+cmd|x", "-cmd", "@SUM(1)", "\tx"):
            with self.subTest(value=value):
                self.assertTrue(services.safe_cell(value).startswith("'"))

    def test_numbers_phones_and_text_untouched(self):
        for value in ("+919876543210", "-5", "9876543210", "Asha Pupil", "", "12.50"):
            with self.subTest(value=value):
                self.assertEqual(services.safe_cell(value), value)
        self.assertEqual(services.safe_cell(None), "")
        self.assertEqual(services.safe_cell(True), "Yes")
        self.assertEqual(services.safe_cell(date(2025, 1, 2)), "2025-01-02")
        self.assertEqual(services.safe_cell(Decimal("5.00")), Decimal("5.00"))


class StudentExportBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.accountant = User.objects.create_user(
            "acc", "acc@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="accountant"))
        cls.hr_user = User.objects.create_user(
            "hrm", "hr@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="hr_manager"))
        cls.principal = User.objects.create_user(
            "princ", "pr@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))
        limited = Role.all_objects.create(
            school=cls.a, name="Exporter", code="exporter", permissions=["exports.students"])
        cls.limited = User.objects.create_user(
            "lim", "lim@example.com", PW, school=cls.a, role=limited)
        cls.s1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make_student(cls.a, cls.class2, cls.sec2, first="Ben", roll=1)
        cls.s3 = make_student(cls.a, cls.class1, cls.sec1, first="Cara", roll=2)
        cls.s_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        student_services.add_guardian(
            cls.s1, name="Mr Asha", relation="father", phone="9111111111", is_primary=True)
        head = FeeHead.all_objects.create(school=cls.a, name="Tuition")
        FeeStructure.all_objects.create(
            school=cls.a, session=cls.session_a, school_class=cls.class1,
            fee_head=head, amount=Decimal("1000"))
        fee_services.generate_invoices(
            school=cls.a, session=cls.session_a, school_class=cls.class1, fee_heads=[head],
            title="T1", due_date=fee_services.local_today(cls.a) + timedelta(days=30))
        fee_services.record_payment(
            Invoice.all_objects.get(student=cls.s1), amount=Decimal("1000"), method="cash")

    def export(self, **params):
        return self.client.get(reverse("exports:students"), params)

    def names(self, response):
        headers, rows = parse(response)
        return {r[headers.index("Name")] for r in rows}


class StudentExportTests(StudentExportBase):
    def test_all_students_scoped_with_expected_columns(self):
        self.client.force_login(self.accountant)
        resp = self.export()
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        self.assertIn("attachment", resp["Content-Disposition"])
        self.assertEqual(resp["Cache-Control"], "private, no-store")
        headers, rows = parse(resp)
        self.assertEqual(headers[:3], ["Admission no", "Name", "Class"])
        self.assertIn("Fee status", headers)
        self.assertEqual(self.names(resp), {"Asha Pupil", "Ben Pupil", "Cara Pupil"})
        self.assertNotIn("Bob Pupil", self.names(resp))
        asha = [r for r in rows if r[1] == "Asha Pupil"][0]
        self.assertEqual((asha[2], asha[3], asha[9], asha[11]), ("Class 1", "A", "Mr Asha", "9111111111"))

    def test_no_id_or_salary_columns(self):
        self.client.force_login(self.accountant)
        headers, _rows = parse(self.export())
        text = " ".join(headers).lower()
        for word in ("aadhaar", "pan", "bank", "salary"):
            self.assertNotIn(word, text)

    def test_class_and_status_filters(self):
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(cls=self.class2.pk)), {"Ben Pupil"})
        student_services.change_status(student=self.s3, new_status="withdrawn", reason="x", user=None)
        self.assertEqual(self.names(self.export(status="withdrawn")), {"Cara Pupil"})
        self.assertEqual(self.names(self.export(status="enrolled")), {"Asha Pupil", "Ben Pupil"})

    def test_class_of_other_school_ignored(self):
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(cls=self.class_b.pk)),
                         {"Asha Pupil", "Ben Pupil", "Cara Pupil"})

    def test_fee_filters(self):
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(fee="paid")), {"Asha Pupil"})
        self.assertEqual(self.names(self.export(fee="unpaid")), {"Cara Pupil"})
        self.assertEqual(self.names(self.export(fee="none")), {"Ben Pupil"})
        fee_services.record_payment(
            Invoice.all_objects.get(student=self.s3), amount=Decimal("100"), method="cash")
        self.assertEqual(self.names(self.export(fee="unpaid")), {"Cara Pupil"})  # partly paid
        headers, rows = parse(self.export(fee="unpaid"))
        row = rows[0]
        self.assertEqual((row[headers.index("Fees paid")], row[headers.index("Fees balance")],
                          row[headers.index("Fee status")]), ("100.00", "900.00", "partial"))

    def test_fee_filter_and_columns_need_fee_permission(self):
        self.client.force_login(self.limited)
        resp = self.export(fee="paid")
        headers, _rows = parse(resp)
        self.assertNotIn("Fee status", headers)
        self.assertEqual(self.names(resp), {"Asha Pupil", "Ben Pupil", "Cara Pupil"})

    def test_formula_in_name_is_neutralised(self):
        Student.all_objects.filter(pk=self.s1.pk).update(first_name="=HYPERLINK(1)")
        self.client.force_login(self.accountant)
        self.assertIn("'=HYPERLINK(1) Pupil", self.names(self.export()))

    def test_audit_entry_without_data(self):
        self.client.force_login(self.accountant)
        self.export(fee="paid")
        entry = AuditLog.objects.get(action="EXPORT_STUDENTS")
        self.assertEqual(entry.metadata["fee"], "paid")
        self.assertNotIn("Asha", entry.message)

    def test_permissions(self):
        for user, code in ((self.teacher_a, 403), (self.hr_user, 403), (self.accountant, 200),
                           (self.principal, 200), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.export().status_code, code)
        self.client.logout()
        self.assertEqual(self.export().status_code, 302)

    def test_row_limit(self):
        from unittest import mock
        self.client.force_login(self.accountant)
        with mock.patch("apps.exports.services.MAX_ROWS", 1):
            resp = self.export()
        self.assertEqual(resp.status_code, 302)

    @unittest.skipUnless(openpyxl, "openpyxl is not installed")
    def test_xlsx_download(self):
        self.client.force_login(self.accountant)
        resp = self.export(fmt="xlsx", cls=self.class2.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        ws = openpyxl.load_workbook(io.BytesIO(resp.content)).active
        values = [[c.value for c in row] for row in ws.iter_rows()]
        self.assertEqual(values[0][1], "Name")
        self.assertEqual(values[1][1], "Ben Pupil")
        self.assertEqual(len(values), 2)


class ExportPageTests(StudentExportBase):
    def test_page_by_permission(self):
        for user, code in ((self.teacher_a, 403), (self.accountant, 200), (self.hr_user, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("exports:home")).status_code, code)
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("exports:home"))
        self.assertTrue(resp.context["can_students"])
        self.assertFalse(resp.context["can_staff"])


class StaffExportTests(HRBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.hr_user = User.objects.create_user(
            "hrm", "hr@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="hr_manager"))

    def export(self, **params):
        return self.client.get(reverse("exports:staff"), params)

    def usernames(self, response):
        headers, rows = parse(response)
        return {r[headers.index("Username")] for r in rows}

    def test_default_lists_employed_staff_only_of_this_school(self):
        self.client.force_login(self.hr_user)
        resp = self.export()
        self.assertEqual(resp.status_code, 200)
        names = self.usernames(resp)
        self.assertIn("teacher_a", names)
        self.assertNotIn("teacher_b", names)
        headers, _rows = parse(resp)
        for word in ("salary", "aadhaar", "pan", "bank"):
            self.assertNotIn(word, " ".join(headers).lower())

    def test_left_and_role_filters(self):
        hr_services.separate_staff(
            self.profile, status="resigned", left_on=date(2025, 6, 15), reason="Moved", by=self.admin_a)
        self.client.force_login(self.hr_user)
        self.assertNotIn("teacher_a", self.usernames(self.export()))
        left = self.export(status="left")
        self.assertEqual(self.usernames(left), {"teacher_a"})
        headers, rows = parse(left)
        self.assertEqual(rows[0][headers.index("Employment status")], "Resigned")
        self.assertEqual(rows[0][headers.index("Last working day")], "2025-06-15")
        self.assertEqual(self.usernames(self.export(status="all", role="teacher")), {"teacher_a"})

    def test_on_leave_filter(self):
        today = att.local_today(self.a)
        self.make_leave(self.teacher_a, self.casual, today, today, 1, "approved")
        self.client.force_login(self.hr_user)
        self.assertEqual(self.usernames(self.export(status="on_leave")), {"teacher_a"})

    def test_invalid_status_falls_back_to_default(self):
        self.client.force_login(self.hr_user)
        self.assertEqual(self.export(status="bogus").status_code, 200)

    def test_permissions_and_audit(self):
        for user, code in ((self.teacher_a, 403), (self.accountant, 403), (self.principal, 200),
                           (self.hr_user, 200), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.export().status_code, code)
        self.assertTrue(AuditLog.objects.filter(action="EXPORT_STAFF").exists())

    def test_other_school_admin_sees_only_own(self):
        self.client.force_login(self.admin_b)
        names = self.usernames(self.export(status="all"))
        self.assertNotIn("teacher_a", names)
        self.assertIn("admin_b", names)