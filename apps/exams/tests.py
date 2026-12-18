from decimal import Decimal

from django.urls import reverse

from apps.academics.models import Subject, SubjectAssignment
from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.students import services as student_services
from apps.tenants.models import AcademicSession

from . import services
from .models import Exam, ExamSubject, GradeBand, MarkEntry

PW = erp_testkit.PW


class ExamBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        services.create_default_bands(cls.a)
        cls.session_b = AcademicSession.all_objects.get(school=cls.b)
        cls.maths = Subject.all_objects.create(school=cls.a, name="Maths", code="MATH")
        cls.english = Subject.all_objects.create(school=cls.a, name="English", code="ENG")
        cls.maths_b = Subject.all_objects.create(school=cls.b, name="Maths B", code="MATH")
        cls.stu1 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.stu2 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.stu_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        cls.exam = Exam.all_objects.create(school=cls.a, session=cls.session_a, name="Term 1")
        cls.es_math = ExamSubject.all_objects.create(
            school=cls.a, exam=cls.exam, school_class=cls.class1, subject=cls.maths,
            max_marks=100, pass_marks=33)
        cls.es_eng = ExamSubject.all_objects.create(
            school=cls.a, exam=cls.exam, school_class=cls.class1, subject=cls.english,
            max_marks=50, pass_marks=20)
        cls.exam_b = Exam.all_objects.create(school=cls.b, session=cls.session_b, name="B Term")
        cls.es_b = ExamSubject.all_objects.create(
            school=cls.b, exam=cls.exam_b, school_class=cls.class_b, subject=cls.maths_b,
            max_marks=100, pass_marks=33)
        SubjectAssignment.all_objects.create(
            school=cls.a, section=cls.sec1, subject=cls.maths, teacher=cls.teacher_a)
        role = Role.all_objects.get(school=cls.a, code="teacher")
        cls.teacher2 = User.objects.create_user(
            "teacher2", "t2@example.com", PW, school=cls.a, role=role)

    def put(self, es, student, marks=None, absent=False):
        return MarkEntry.all_objects.create(
            school=self.a, exam_subject=es, student=student,
            marks=None if marks is None else Decimal(str(marks)), is_absent=absent)

    def marks_url(self, es, section):
        return reverse("exams:marks_entry", args=[es.pk, section.pk])


class GradeTests(ExamBase):
    def test_defaults_created_once(self):
        self.assertEqual(services.create_default_bands(self.a), 0)
        self.assertEqual(services.create_default_bands(self.b), 8)
        self.assertEqual(GradeBand.all_objects.filter(school=self.b).count(), 8)

    def test_grade_for(self):
        bands = list(GradeBand.all_objects.filter(school=self.a).order_by("-min_percent"))
        cases = [("95", "A1"), ("91", "A1"), ("90.99", "A2"), ("71", "B1"),
                 ("33", "D"), ("32.99", "E"), ("0", "E")]
        for percent, expected in cases:
            with self.subTest(percent=percent):
                self.assertEqual(services.grade_for(Decimal(percent), bands).grade, expected)

    def test_create_band(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:grade_create"), {"grade": "X", "min_percent": "10", "remark": ""})
        self.assertTrue(GradeBand.all_objects.filter(school=self.a, grade="X").exists())

    def test_duplicate_grade_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:grade_create"), {"grade": "a1", "min_percent": "99.5"})
        self.assertEqual(GradeBand.all_objects.filter(school=self.a, grade__iexact="a1").count(), 1)

    def test_duplicate_threshold_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:grade_create"), {"grade": "Z", "min_percent": "91"})
        self.assertFalse(GradeBand.all_objects.filter(school=self.a, grade="Z").exists())

    def test_percent_out_of_range_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:grade_create"), {"grade": "Z", "min_percent": "120"})
        self.assertFalse(GradeBand.all_objects.filter(school=self.a, grade="Z").exists())

    def test_teacher_cannot_manage_scale(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("exams:grade_create"), {"grade": "Z", "min_percent": "5"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.client.get(reverse("exams:grade_list")).status_code, 200)

    def test_cannot_delete_other_school_band(self):
        services.create_default_bands(self.b)
        band = GradeBand.all_objects.filter(school=self.b).first()
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.post(reverse("exams:grade_delete", args=[band.pk])).status_code, 404)

    def test_defaults_view_refuses_when_scale_exists(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:grade_defaults"))
        self.assertEqual(GradeBand.all_objects.filter(school=self.a).count(), 8)


class ResultComputationTests(ExamBase):
    def rows_by_code(self, report):
        return {r["exam_subject"].subject.code: r for r in report["rows"]}

    def test_pass(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, 40)
        rep = services.student_report(self.exam, self.stu1)
        self.assertEqual(rep["result"], "pass")
        self.assertEqual(rep["total"], Decimal("120"))
        self.assertEqual(rep["total_max"], Decimal("150"))
        self.assertEqual(rep["percentage"], Decimal("80.00"))
        self.assertEqual(rep["grade"], "B1")

    def test_failed_subject_fails_result(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, 10)
        rep = services.student_report(self.exam, self.stu1)
        self.assertEqual(self.rows_by_code(rep)["ENG"]["status"], "fail")
        self.assertEqual(rep["result"], "fail")

    def test_absent_counts_as_fail_and_zero(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, absent=True)
        rep = services.student_report(self.exam, self.stu1)
        self.assertEqual(self.rows_by_code(rep)["ENG"]["status"], "absent")
        self.assertEqual(rep["total"], Decimal("80"))
        self.assertEqual(rep["result"], "fail")

    def test_missing_marks_make_result_pending(self):
        self.put(self.es_math, self.stu1, 80)
        rep = services.student_report(self.exam, self.stu1)
        self.assertEqual(rep["result"], "pending")
        self.assertIsNone(rep["percentage"])

    def test_pass_boundary_is_inclusive(self):
        self.put(self.es_math, self.stu1, 33)
        self.put(self.es_eng, self.stu1, 20)
        rep = services.student_report(self.exam, self.stu1)
        self.assertEqual(rep["result"], "pass")

    def test_no_enrollment_in_exam_session_gives_none(self):
        self.assertIsNone(services.student_report(self.exam_b, self.stu1))


class MarkEntryModelTests(ExamBase):
    def test_marks_above_max_rejected(self):
        with self.assertRaises(ValueError):
            self.put(self.es_math, self.stu1, 101)

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            self.put(self.es_math, self.stu1, -1)

    def test_absent_with_marks_rejected(self):
        with self.assertRaises(ValueError):
            MarkEntry.all_objects.create(
                school=self.a, exam_subject=self.es_math, student=self.stu1,
                marks=Decimal("5"), is_absent=True)

    def test_student_of_other_school_rejected(self):
        with self.assertRaises(ValueError):
            MarkEntry.all_objects.create(
                school=self.a, exam_subject=self.es_math, student=self.stu_b, marks=Decimal("5"))

    def test_pass_marks_above_max_rejected(self):
        with self.assertRaises(ValueError):
            ExamSubject.all_objects.create(
                school=self.a, exam=self.exam, school_class=self.class2, subject=self.maths,
                max_marks=50, pass_marks=60)


class MarksEntryViewTests(ExamBase):
    def post(self, es, section, data):
        return self.client.post(self.marks_url(es, section), data)

    def test_teacher_saves_marks_and_absent(self):
        self.client.force_login(self.teacher_a)
        resp = self.post(self.es_math, self.sec1, {
            f"marks_{self.stu1.pk}": "80", f"marks_{self.stu2.pk}": "",
            f"absent_{self.stu2.pk}": "on"})
        self.assertEqual(resp.status_code, 302)
        m1 = MarkEntry.all_objects.get(exam_subject=self.es_math, student=self.stu1)
        m2 = MarkEntry.all_objects.get(exam_subject=self.es_math, student=self.stu2)
        self.assertEqual(m1.marks, Decimal("80.00"))
        self.assertTrue(m2.is_absent)
        self.assertEqual(m1.entered_by_id, self.teacher_a.pk)
        self.assertTrue(AuditLog.objects.filter(action="MARKS_SAVED").exists())

    def test_update_changes_existing_row(self):
        self.client.force_login(self.teacher_a)
        self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": "80"})
        self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": "90"})
        rows = MarkEntry.all_objects.filter(exam_subject=self.es_math, student=self.stu1)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().marks, Decimal("90.00"))

    def test_blank_clears_mark(self):
        self.client.force_login(self.teacher_a)
        self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": "80"})
        self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": ""})
        self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_one_bad_row_saves_nothing(self):
        self.client.force_login(self.teacher_a)
        self.post(self.es_math, self.sec1, {
            f"marks_{self.stu1.pk}": "80", f"marks_{self.stu2.pk}": "101"})
        self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_invalid_values_rejected(self):
        self.client.force_login(self.teacher_a)
        for bad in ("abc", "NaN", "Infinity", "-5", "1e30"):
            with self.subTest(value=bad):
                self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": bad})
                self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_absent_with_marks_rejected(self):
        self.client.force_login(self.teacher_a)
        self.post(self.es_math, self.sec1, {
            f"marks_{self.stu1.pk}": "50", f"absent_{self.stu1.pk}": "on"})
        self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_unassigned_teacher_gets_404(self):
        self.client.force_login(self.teacher2)
        self.assertEqual(self.client.get(self.marks_url(self.es_math, self.sec1)).status_code, 404)

    def test_teacher_cannot_enter_other_subject(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(self.marks_url(self.es_eng, self.sec1)).status_code, 404)

    def test_admin_can_enter_any_subject(self):
        self.client.force_login(self.admin_a)
        self.post(self.es_eng, self.sec1, {f"marks_{self.stu1.pk}": "45"})
        self.assertEqual(
            MarkEntry.all_objects.get(exam_subject=self.es_eng, student=self.stu1).marks,
            Decimal("45.00"))

    def test_section_of_other_class_404(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.marks_url(self.es_math, self.sec2)).status_code, 404)

    def test_published_exam_locks_marks(self):
        Exam.all_objects.filter(pk=self.exam.pk).update(is_published=True)
        self.client.force_login(self.admin_a)
        self.post(self.es_math, self.sec1, {f"marks_{self.stu1.pk}": "80"})
        self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_other_school_exam_subject_404(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.marks_url(self.es_b, self.sec_b)).status_code, 404)

    def test_service_rejects_student_of_other_section(self):
        with self.assertRaises(services.ExamError):
            services.save_marks(self.es_math, self.sec1, {self.stu_b.pk: ("50", False)}, self.admin_a)

    def test_withdrawn_student_not_listed(self):
        student_services.change_status(
            student=self.stu2, new_status="withdrawn", reason="Left", user=None)
        self.client.force_login(self.admin_a)
        resp = self.client.get(self.marks_url(self.es_math, self.sec1))
        self.assertEqual(len(resp.context["rows"]), 1)

    def test_anonymous_redirected(self):
        resp = self.client.get(self.marks_url(self.es_math, self.sec1))
        self.assertEqual(resp.status_code, 302)


class ExamSetupTests(ExamBase):
    def data(self, **extra):
        d = {"name": "Term 2", "session": self.session_a.pk, "start_date": "", "end_date": ""}
        d.update(extra)
        return d

    def test_create_exam(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("exams:new"), self.data())
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Exam.all_objects.filter(school=self.a, name="Term 2").exists())

    def test_duplicate_name_in_session_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("exams:new"), self.data(name="term 1"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Exam.all_objects.filter(school=self.a).count(), 1)

    def test_session_of_other_school_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("exams:new"), self.data(session=self.session_b.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Exam.all_objects.filter(name="Term 2").exists())

    def test_end_before_start_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("exams:new"), self.data(start_date="2026-09-10", end_date="2026-09-01"))
        self.assertEqual(resp.status_code, 200)

    def test_teacher_can_list_but_not_create(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("exams:list")).status_code, 200)
        self.assertEqual(self.client.post(reverse("exams:new"), self.data()).status_code, 403)

    def test_list_scoped(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("exams:list"))
        self.assertContains(resp, "Term 1")
        self.assertNotContains(resp, "B Term")

    def test_detail_other_school_404(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("exams:detail", args=[self.exam_b.pk])).status_code, 404)

    def subject_data(self, **extra):
        d = {"school_class": self.class2.pk, "subject": self.english.pk,
             "max_marks": "100", "pass_marks": "33"}
        d.update(extra)
        return d

    def test_add_exam_subject(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_add", args=[self.exam.pk]), self.subject_data())
        self.assertTrue(ExamSubject.all_objects.filter(
            exam=self.exam, school_class=self.class2, subject=self.english).exists())

    def test_duplicate_exam_subject_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_add", args=[self.exam.pk]),
                         self.subject_data(school_class=self.class1.pk, subject=self.maths.pk))
        self.assertEqual(ExamSubject.all_objects.filter(
            exam=self.exam, school_class=self.class1, subject=self.maths).count(), 1)

    def test_pass_above_max_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_add", args=[self.exam.pk]),
                         self.subject_data(max_marks="50", pass_marks="60"))
        self.assertFalse(ExamSubject.all_objects.filter(
            exam=self.exam, school_class=self.class2).exists())

    def test_other_school_subject_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_add", args=[self.exam.pk]),
                         self.subject_data(subject=self.maths_b.pk))
        self.assertFalse(ExamSubject.all_objects.filter(
            exam=self.exam, school_class=self.class2).exists())

    def test_delete_exam_subject_removes_marks(self):
        self.put(self.es_eng, self.stu1, 40)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_delete", args=[self.es_eng.pk]))
        self.assertFalse(ExamSubject.all_objects.filter(pk=self.es_eng.pk).exists())
        self.assertEqual(MarkEntry.all_objects.count(), 0)

    def test_delete_blocked_when_published(self):
        Exam.all_objects.filter(pk=self.exam.pk).update(is_published=True)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:subject_delete", args=[self.es_eng.pk]))
        self.assertTrue(ExamSubject.all_objects.filter(pk=self.es_eng.pk).exists())

    def test_publish_and_unpublish(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:publish", args=[self.exam.pk]), {"action": "publish"})
        self.exam.refresh_from_db()
        self.assertTrue(self.exam.is_published)
        self.assertTrue(AuditLog.objects.filter(action="EXAM_PUBLISHED").exists())
        self.client.post(reverse("exams:publish", args=[self.exam.pk]), {"action": "unpublish"})
        self.exam.refresh_from_db()
        self.assertFalse(self.exam.is_published)

    def test_cannot_publish_exam_without_subjects(self):
        empty = Exam.all_objects.create(school=self.a, session=self.session_a, name="Empty")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("exams:publish", args=[empty.pk]), {"action": "publish"})
        empty.refresh_from_db()
        self.assertFalse(empty.is_published)

    def test_teacher_cannot_publish(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("exams:publish", args=[self.exam.pk]), {"action": "publish"})
        self.assertEqual(resp.status_code, 403)


class ResultViewTests(ExamBase):
    def results_url(self, section):
        return reverse("exams:section_results", args=[self.exam.pk, section.pk])

    def test_section_results_page(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, 40)
        self.client.force_login(self.admin_a)
        resp = self.client.get(self.results_url(self.sec1))
        self.assertContains(resp, "Asha")
        self.assertContains(resp, "Ben")
        self.assertContains(resp, "B1")

    def test_section_without_exam_subjects_redirects(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.results_url(self.sec2)).status_code, 302)

    def test_other_school_section_404(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.results_url(self.sec_b)).status_code, 404)

    def test_report_card_for_staff(self):
        self.put(self.es_math, self.stu1, 80)
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("exams:report_card", args=[self.exam.pk, self.stu1.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Asha")

    def test_report_card_other_school_student_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("exams:report_card", args=[self.exam.pk, self.stu_b.pk]))
        self.assertEqual(resp.status_code, 404)


class PortalResultTests(ExamBase):
    def parent_for(self, student, phone="9444444444"):
        link = student_services.add_guardian(student, name="P", relation="mother", phone=phone)
        user, _pw = student_services.create_guardian_login(link.guardian)
        return user

    def publish(self):
        Exam.all_objects.filter(pk=self.exam.pk).update(is_published=True)

    def test_unpublished_results_hidden(self):
        self.put(self.es_math, self.stu1, 80)
        self.client.force_login(self.parent_for(self.stu1))
        resp = self.client.get(reverse("exams:portal_results", args=[self.stu1.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Term 1")
        resp = self.client.get(reverse("exams:portal_report", args=[self.stu1.pk, self.exam.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_published_results_visible(self):
        self.put(self.es_math, self.stu1, 80)
        self.put(self.es_eng, self.stu1, 40)
        self.publish()
        self.client.force_login(self.parent_for(self.stu1))
        self.assertContains(
            self.client.get(reverse("exams:portal_results", args=[self.stu1.pk])), "Term 1")
        resp = self.client.get(reverse("exams:portal_report", args=[self.stu1.pk, self.exam.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Asha")

    def test_other_childs_results_404(self):
        self.publish()
        self.client.force_login(self.parent_for(self.stu1))
        self.assertEqual(
            self.client.get(reverse("exams:portal_results", args=[self.stu2.pk])).status_code, 404)
        resp = self.client.get(reverse("exams:portal_report", args=[self.stu2.pk, self.exam.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_parent_cannot_open_staff_report(self):
        self.publish()
        self.client.force_login(self.parent_for(self.stu1))
        resp = self.client.get(reverse("exams:report_card", args=[self.exam.pk, self.stu1.pk]))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.client.get(reverse("exams:list")).status_code, 403)