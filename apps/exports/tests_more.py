import csv
import io
from datetime import date

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.exams.tests import ExamBase
from apps.students import services as student_services
from apps.students.models import Enrollment
from apps.tenants.models import AcademicSession

from . import services
from .tests import StudentExportBase, parse

make_student = erp_testkit.make_student


class CompetitionRankTests(StudentExportBase):
    def test_ranks(self):
        self.assertEqual(services.competition_ranks([90, 90, 80, 70]), [1, 1, 3, 4])
        self.assertEqual(services.competition_ranks([50, 80, 80]), [3, 1, 1])
        self.assertEqual(services.competition_ranks([]), [])


class SessionExportTests(StudentExportBase):
    def new_session(self, current):
        return AcademicSession.all_objects.create(
            school=self.a, name="2027-28", start_date=date(2027, 4, 1),
            end_date=date(2028, 3, 31), is_current=current)

    def test_previous_session_class_filter(self):
        s2 = self.new_session(current=False)
        Enrollment.all_objects.create(
            school=self.a, student=self.s1, session=s2, school_class=self.class2, section=self.sec2)
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(session=s2.pk, cls=self.class2.pk)), {"Asha Pupil"})
        self.assertEqual(self.names(self.export(cls=self.class2.pk)), {"Ben Pupil"})

    def test_previous_session_fees(self):
        self.new_session(current=True)
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(fee="paid")), set())
        self.assertEqual(self.names(self.export(session=self.session_a.pk, fee="paid")), {"Asha Pupil"})

    def test_other_school_session_is_ignored(self):
        session_b = AcademicSession.all_objects.get(school=self.b)
        self.client.force_login(self.accountant)
        self.assertEqual(self.names(self.export(session=session_b.pk, cls=self.class2.pk)), {"Ben Pupil"})

    def test_ex_student_keeps_last_known_class(self):
        student_services.change_status(student=self.s3, new_status="withdrawn", reason="x", user=None)
        self.new_session(current=True)
        self.client.force_login(self.accountant)
        headers, rows = parse(self.export(status="withdrawn"))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row[2], row[headers.index("Class from session")]), ("Class 1", "2026-27"))

    def test_audit_records_session(self):
        self.client.force_login(self.accountant)
        self.export(session=self.session_a.pk)
        entry = AuditLog.objects.filter(action="EXPORT_STUDENTS").latest("id")
        self.assertEqual(entry.metadata["session_id"], self.session_a.pk)


class ToppersTests(ExamBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.principal = User.objects.create_user(
            "princ", "pr@example.com", erp_testkit.PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))

    def export(self, **params):
        params.setdefault("exam", self.exam.pk)
        return self.client.get(reverse("exports:toppers"), params)

    def marks(self, student, math, eng):
        self.put(self.es_math, student, math)
        self.put(self.es_eng, student, eng)

    def test_only_passed_students_are_ranked(self):
        self.marks(self.stu1, 90, 45)   # 90.00 %
        self.marks(self.stu2, 80, 10)   # fails English
        self.client.force_login(self.principal)
        resp = self.export()
        self.assertEqual(resp.status_code, 200)
        headers, rows = parse(resp)
        self.assertEqual(headers[:4], ["Class rank", "Overall rank", "Admission no", "Name"])
        self.assertEqual([r[3] for r in rows], ["Asha Pupil"])
        self.assertEqual((rows[0][0], rows[0][8]), ("1", "90.00"))

    def test_pending_results_are_excluded(self):
        self.put(self.es_math, self.stu1, 90)
        self.client.force_login(self.principal)
        self.assertEqual(self.export().status_code, 302)

    def test_ties_share_a_rank_and_top_n_applies(self):
        cara = make_student(self.a, self.class1, self.sec1, first="Cara", roll=3)
        self.marks(self.stu1, 90, 45)
        self.marks(cara, 90, 45)
        self.marks(self.stu2, 80, 40)
        self.client.force_login(self.principal)
        headers, rows = parse(self.export())
        self.assertEqual([(r[3], r[0]) for r in rows],
                         [("Asha Pupil", "1"), ("Cara Pupil", "1"), ("Ben Pupil", "3")])
        _h, top1 = parse(self.export(top="1"))
        self.assertEqual({r[3] for r in top1}, {"Asha Pupil", "Cara Pupil"})

    def test_class_filter_and_other_school_class(self):
        self.marks(self.stu1, 90, 45)
        self.client.force_login(self.principal)
        _h, rows = parse(self.export(cls=self.class_b.pk))  # other school: ignored
        self.assertEqual([r[3] for r in rows], ["Asha Pupil"])
        self.assertEqual(self.export(cls=self.class2.pk).status_code, 302)  # no results there

    def test_exam_parameter_rules(self):
        self.marks(self.stu1, 90, 45)
        self.client.force_login(self.admin_a)
        for exam in ("abc", "", str(self.exam_b.pk), "999999"):
            with self.subTest(exam=exam):
                self.assertEqual(self.export(exam=exam).status_code, 302)

    def test_top_value_is_clamped(self):
        self.marks(self.stu1, 90, 45)
        self.client.force_login(self.principal)
        self.assertEqual(self.export(top="9999").status_code, 200)
        self.assertEqual(self.export(top="abc").status_code, 200)

    def test_permissions(self):
        self.marks(self.stu1, 90, 45)
        for user, code in ((self.teacher_a, 403), (self.principal, 200), (self.admin_a, 200)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.export().status_code, code)
        self.client.logout()
        self.assertEqual(self.export().status_code, 302)

    def test_audit_without_names(self):
        self.marks(self.stu1, 90, 45)
        self.client.force_login(self.principal)
        self.export()
        entry = AuditLog.objects.get(action="EXPORT_TOPPERS")
        self.assertEqual(entry.metadata["exam_id"], self.exam.pk)
        self.assertNotIn("Asha", entry.message)

    def test_home_shows_toppers_form_to_principal_only(self):
        self.client.force_login(self.principal)
        self.assertTrue(self.client.get(reverse("exports:home")).context["can_results"])
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("exports:home")).status_code, 403)