from datetime import time

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit

from . import services
from .models import Period, Subject, SubjectAssignment, TimetableEntry

PW = erp_testkit.PW


class TTBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role_a = Role.all_objects.get(school=cls.a, code="teacher")
        role_b = Role.all_objects.get(school=cls.b, code="teacher")
        cls.teacher2 = User.objects.create_user(
            "teacher2", "t2@example.com", PW, school=cls.a, role=role_a)
        cls.teacher_b = User.objects.create_user(
            "teacher_b", "tb@example.com", PW, school=cls.b, role=role_b)
        cls.maths = Subject.all_objects.create(school=cls.a, name="Maths", code="MATH")
        cls.maths_b = Subject.all_objects.create(school=cls.b, name="Maths B", code="MATH")
        cls.english = Subject.all_objects.create(school=cls.a, name="English", code="ENG")
        cls.p1 = Period.all_objects.create(
            school=cls.a, name="Period 1", order=1, start_time=time(9, 0), end_time=time(9, 45))
        cls.p2 = Period.all_objects.create(
            school=cls.a, name="Period 2", order=2, start_time=time(9, 45), end_time=time(10, 30))
        cls.brk = Period.all_objects.create(
            school=cls.a, name="Break", order=3, start_time=time(10, 30),
            end_time=time(10, 45), is_break=True)
        cls.p_b = Period.all_objects.create(
            school=cls.b, name="B Period 1", order=1, start_time=time(9, 0), end_time=time(9, 45))
        cls.asg1 = SubjectAssignment.all_objects.create(
            school=cls.a, section=cls.sec1, subject=cls.maths, teacher=cls.teacher_a)
        cls.asg2 = SubjectAssignment.all_objects.create(
            school=cls.a, section=cls.sec2, subject=cls.maths, teacher=cls.teacher_a)
        cls.asg_b = SubjectAssignment.all_objects.create(
            school=cls.b, section=cls.sec_b, subject=cls.maths_b, teacher=cls.teacher_b)

    def save_cells(self, section, **cells):
        """cells: {"<day>_<period_pk>": value}"""
        data = {f"cell_{k}": v for k, v in cells.items()}
        return self.client.post(reverse("academics:section_timetable_save", args=[section.pk]), data)


class SubjectTests(TTBase):
    def test_create_subject_uppercases_code(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:subject_create"), {"name": "Art", "code": "art"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Subject.all_objects.filter(school=self.a, code="ART").exists())

    def test_duplicate_code_rejected_case_insensitive(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:subject_create"), {"name": "Maths 2", "code": "math"})
        self.assertEqual(Subject.all_objects.filter(school=self.a, code__iexact="math").count(), 1)

    def test_same_code_allowed_in_other_school(self):
        self.assertEqual(Subject.all_objects.filter(code="MATH").count(), 2)

    def test_teacher_cannot_create(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("academics:subject_create"), {"name": "X", "code": "X"})
        self.assertEqual(resp.status_code, 403)

    def test_delete_blocked_when_assigned(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:subject_delete", args=[self.maths.pk]))
        self.assertTrue(Subject.all_objects.filter(pk=self.maths.pk).exists())

    def test_delete_unassigned(self):
        art = Subject.all_objects.create(school=self.a, name="Art", code="ART")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:subject_delete", args=[art.pk]))
        self.assertFalse(Subject.all_objects.filter(pk=art.pk).exists())

    def test_list_scoped(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:subject_list"))
        self.assertContains(resp, "Maths")
        self.assertNotContains(resp, "Maths B")

    def test_cannot_delete_other_school_subject(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:subject_delete", args=[self.maths_b.pk]))
        self.assertEqual(resp.status_code, 404)


class PeriodTests(TTBase):
    def data(self, **extra):
        d = {"name": "Period 4", "order": "4", "start_time": "10:45", "end_time": "11:30"}
        d.update(extra)
        return d

    def test_create(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:period_create"), self.data())
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Period.all_objects.filter(school=self.a, name="Period 4").exists())

    def test_end_before_start_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("academics:period_create"), self.data(start_time="12:00", end_time="11:00"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Period.all_objects.filter(name="Period 4").exists())

    def test_overlap_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("academics:period_create"), self.data(start_time="09:30", end_time="10:00"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Period.all_objects.filter(name="Period 4").exists())

    def test_adjacent_allowed(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(
            reverse("academics:period_create"), self.data(start_time="10:45", end_time="11:00"))
        self.assertEqual(resp.status_code, 302)

    def test_duplicate_order_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:period_create"), self.data(order="1"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Period.all_objects.filter(name="Period 4").exists())

    def test_teacher_cannot_create(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("academics:period_create"), self.data())
        self.assertEqual(resp.status_code, 403)

    def test_delete_removes_entries(self):
        services.save_section_timetable(self.sec1, {(0, self.p1): self.asg1})
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:period_delete", args=[self.p1.pk]))
        self.assertEqual(TimetableEntry.all_objects.filter(section=self.sec1).count(), 0)


class AssignmentTests(TTBase):
    def url(self, name, *args):
        return reverse(f"academics:{name}", args=args)

    def test_assign_with_teacher(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_create", self.sec1.pk),
                         {"subject": self.english.pk, "teacher": self.teacher2.pk})
        asg = SubjectAssignment.all_objects.get(section=self.sec1, subject=self.english)
        self.assertEqual(asg.teacher_id, self.teacher2.pk)

    def test_duplicate_subject_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_create", self.sec1.pk), {"subject": self.maths.pk})
        self.assertEqual(SubjectAssignment.all_objects.filter(section=self.sec1, subject=self.maths).count(), 1)

    def test_non_teacher_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_create", self.sec1.pk),
                         {"subject": self.english.pk, "teacher": self.admin_a.pk})
        self.assertFalse(SubjectAssignment.all_objects.filter(section=self.sec1, subject=self.english).exists())

    def test_other_school_subject_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_create", self.sec2.pk), {"subject": self.maths_b.pk})
        self.assertFalse(SubjectAssignment.all_objects.filter(school=self.a, subject=self.maths_b).exists())

    def test_other_school_section_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(self.url("assignment_create", self.sec_b.pk), {"subject": self.maths.pk})
        self.assertEqual(resp.status_code, 404)

    def test_change_teacher(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_teacher", self.asg1.pk), {"teacher": self.teacher2.pk})
        self.asg1.refresh_from_db()
        self.assertEqual(self.asg1.teacher_id, self.teacher2.pk)

    def test_clear_teacher(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_teacher", self.asg1.pk), {"teacher": ""})
        self.asg1.refresh_from_db()
        self.assertIsNone(self.asg1.teacher_id)

    def test_change_teacher_clash_rejected(self):
        services.set_assignment_teacher(self.asg2, self.teacher2)
        services.save_section_timetable(self.sec1, {(0, self.p1): self.asg1})
        services.save_section_timetable(self.sec2, {(0, self.p1): self.asg2})
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_teacher", self.asg2.pk), {"teacher": self.teacher_a.pk})
        self.asg2.refresh_from_db()
        self.assertEqual(self.asg2.teacher_id, self.teacher2.pk)

    def test_teacher_from_other_school_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_teacher", self.asg1.pk), {"teacher": self.teacher_b.pk})
        self.asg1.refresh_from_db()
        self.assertEqual(self.asg1.teacher_id, self.teacher_a.pk)

    def test_delete_removes_entries(self):
        services.save_section_timetable(self.sec1, {(0, self.p1): self.asg1})
        self.client.force_login(self.admin_a)
        self.client.post(self.url("assignment_delete", self.asg1.pk))
        self.assertFalse(SubjectAssignment.all_objects.filter(pk=self.asg1.pk).exists())
        self.assertEqual(TimetableEntry.all_objects.filter(section=self.sec1).count(), 0)

    def test_teacher_can_view_but_not_change(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(self.url("section_subjects", self.sec1.pk)).status_code, 200)
        resp = self.client.post(self.url("assignment_create", self.sec1.pk), {"subject": self.english.pk})
        self.assertEqual(resp.status_code, 403)


class TimetableTests(TTBase):
    def test_save_creates_entry_and_audits(self):
        self.client.force_login(self.admin_a)
        resp = self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.assertEqual(resp.status_code, 302)
        entry = TimetableEntry.all_objects.get(section=self.sec1)
        self.assertEqual((entry.day, entry.period_id), (0, self.p1.pk))
        self.assertTrue(AuditLog.objects.filter(action="TIMETABLE_SAVED").exists())

    def test_teacher_clash_across_sections_rejected(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.save_cells(self.sec2, **{f"0_{self.p1.pk}": self.asg2.pk})
        self.assertEqual(TimetableEntry.all_objects.filter(section=self.sec2).count(), 0)

    def test_same_teacher_different_slot_ok(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.save_cells(self.sec2, **{f"0_{self.p2.pk}": self.asg2.pk})
        self.assertEqual(TimetableEntry.all_objects.filter(section=self.sec2).count(), 1)

    def test_clear_slot(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": ""})
        self.assertEqual(TimetableEntry.all_objects.filter(section=self.sec1).count(), 0)

    def test_replace_assignment(self):
        eng = SubjectAssignment.all_objects.create(school=self.a, section=self.sec1, subject=self.english)
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": eng.pk})
        entry = TimetableEntry.all_objects.get(section=self.sec1)
        self.assertEqual(entry.assignment_id, eng.pk)

    def test_assignment_of_other_section_rejected(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg2.pk})
        self.assertEqual(TimetableEntry.all_objects.count(), 0)

    def test_break_period_cannot_hold_lesson(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.brk.pk}": self.asg1.pk})
        self.assertEqual(TimetableEntry.all_objects.count(), 0)

    def test_one_bad_cell_saves_nothing(self):
        self.client.force_login(self.admin_a)
        self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk, f"1_{self.p1.pk}": "999999"})
        self.assertEqual(TimetableEntry.all_objects.count(), 0)

    def test_service_rejects_other_school_period(self):
        with self.assertRaises(services.TimetableError):
            services.save_section_timetable(self.sec1, {(0, self.p_b): self.asg1})

    def test_model_rejects_assignment_of_other_section(self):
        with self.assertRaises(ValueError):
            TimetableEntry.all_objects.create(
                school=self.a, section=self.sec1, day=0, period=self.p1, assignment=self.asg2)

    def test_teacher_view_only(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(
            self.client.get(reverse("academics:section_timetable", args=[self.sec1.pk])).status_code, 200)
        resp = self.save_cells(self.sec1, **{f"0_{self.p1.pk}": self.asg1.pk})
        self.assertEqual(resp.status_code, 403)

    def test_other_school_section_404(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.get(reverse("academics:section_timetable", args=[self.sec_b.pk])).status_code, 404)
        self.assertEqual(self.save_cells(self.sec_b).status_code, 404)

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse("academics:timetable_home"))
        self.assertEqual(resp.status_code, 302)

    def test_home_scoped(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:timetable_home"))
        self.assertContains(resp, "Class 1-A")
        self.assertNotContains(resp, "B-Class")


class TeacherTimetableTests(TTBase):
    def test_my_timetable_shows_own_entries_only(self):
        services.save_section_timetable(self.sec1, {(0, self.p1): self.asg1})
        self.client.force_login(self.teacher_a)
        self.assertContains(self.client.get(reverse("academics:my_timetable")), "Maths")
        self.client.force_login(self.teacher2)
        self.assertNotContains(self.client.get(reverse("academics:my_timetable")), "Maths")

    def test_teacher_cannot_see_other_teacher(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("academics:teacher_timetable", args=[self.teacher2.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_teacher_can_open_own_by_id(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("academics:teacher_timetable", args=[self.teacher_a.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_admin_can_see_teacher(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:teacher_timetable", args=[self.teacher2.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_admin_cannot_see_other_school_teacher(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:teacher_timetable", args=[self.teacher_b.pk]))
        self.assertEqual(resp.status_code, 404)