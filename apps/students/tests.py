from datetime import date

from django.contrib.auth import authenticate
from django.urls import reverse

from apps.academics.models import SchoolClass
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.core.tenancy import school_context
from apps.tenants.models import AcademicSession, School, SubscriptionPlan

from . import services
from .models import (
    AdmissionApplication, Enrollment, Guardian, StatusHistory, Student, StudentGuardian,
)

make_student = erp_testkit.make_student


class StudentTestBase(erp_testkit.BaseERPTest):
    def admission_data(self, **extra):
        data = {
            "admission_no": "", "first_name": "Riya", "last_name": "Verma",
            "date_of_birth": "2018-05-10", "gender": "F", "blood_group": "", "address": "",
            "admission_date": "2026-04-15", "school_class": self.class1.pk,
            "section": self.sec1.pk, "roll_number": "1",
        }
        data.update(extra)
        return data


class AdmissionTests(StudentTestBase):
    def test_admit_via_view(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:new"), self.admission_data())
        self.assertEqual(resp.status_code, 302)
        student = Student.all_objects.get(school=self.a, first_name="Riya")
        self.assertEqual(student.admission_no, "ADM00001")
        self.assertEqual(student.status, "enrolled")
        enrollment = Enrollment.all_objects.get(student=student)
        self.assertEqual(enrollment.session_id, self.session_a.pk)
        self.assertEqual(enrollment.section_id, self.sec1.pk)
        self.assertEqual(StatusHistory.all_objects.filter(student=student).count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="STUDENT_ADMITTED").exists())

    def test_manual_admission_number_and_duplicate_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:new"), self.admission_data(admission_no="X-100"))
        resp = self.client.post(
            reverse("students:new"), self.admission_data(admission_no="x-100", first_name="Other")
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.all_objects.filter(school=self.a).count(), 1)

    def test_same_admission_number_allowed_in_other_school(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:new"), self.admission_data(admission_no="X-1"))
        self.client.force_login(self.admin_b)
        self.client.post(reverse("students:new"), self.admission_data(
            admission_no="X-1", school_class=self.class_b.pk, section=self.sec_b.pk))
        self.assertEqual(Student.all_objects.filter(admission_no="X-1").count(), 2)

    def test_section_of_other_class_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:new"), self.admission_data(section=self.sec2.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.all_objects.count(), 0)

    def test_class_of_other_school_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:new"), self.admission_data(
            school_class=self.class_b.pk, section=self.sec_b.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.all_objects.count(), 0)

    def test_plan_limit_enforced(self):
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_students=1)
        self.client.force_login(self.admin_a)
        first = self.client.post(reverse("students:new"), self.admission_data())
        self.assertEqual(first.status_code, 302)
        second = self.client.post(reverse("students:new"), self.admission_data(first_name="Second"))
        self.assertEqual(second.status_code, 200)
        self.assertContains(second, "limit")
        self.assertEqual(Student.all_objects.filter(school=self.a).count(), 1)

    def test_no_current_session_blocks_admission(self):
        AcademicSession.all_objects.filter(school=self.a).update(is_current=False)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:new"), self.admission_data())
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Student.all_objects.count(), 0)

    def test_teacher_can_list_but_not_admit(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("students:list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("students:new")).status_code, 403)

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse("students:list"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    def test_edit_student(self):
        s = make_student(self.a, self.class1, self.sec1, first="Old")
        self.client.force_login(self.admin_a)
        data = self.admission_data(admission_no=s.admission_no, first_name="New")
        resp = self.client.post(reverse("students:edit", args=[s.pk]), data)
        self.assertEqual(resp.status_code, 302)
        s.refresh_from_db()
        self.assertEqual(s.first_name, "New")

    def test_enrollment_edit(self):
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:enrollment_edit", args=[s.pk]), {
            "school_class": self.class2.pk, "section": self.sec2.pk, "roll_number": "7",
        })
        self.assertEqual(resp.status_code, 302)
        e = Enrollment.all_objects.get(student=s)
        self.assertEqual(e.school_class_id, self.class2.pk)
        self.assertEqual(e.roll_number, 7)


class IsolationTests(StudentTestBase):
    def test_list_and_detail_scoped(self):
        make_student(self.a, self.class1, self.sec1, first="Alice")
        s_b = make_student(self.b, self.class_b, self.sec_b, first="Bobby")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("students:list"))
        self.assertContains(resp, "Alice")
        self.assertNotContains(resp, "Bobby")
        self.assertEqual(self.client.get(reverse("students:detail", args=[s_b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("students:edit", args=[s_b.pk])).status_code, 404)

    def test_manager_scoping(self):
        make_student(self.a, self.class1, self.sec1)
        make_student(self.b, self.class_b, self.sec_b)
        with school_context(self.a):
            self.assertEqual(Student.objects.count(), 1)
        with school_context(None):
            self.assertEqual(Student.objects.count(), 0)

    def test_filter_by_search_and_class(self):
        make_student(self.a, self.class1, self.sec1, first="Alice")
        make_student(self.a, self.class2, self.sec2, first="Carol")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("students:list"), {"q": "Alice"})
        self.assertContains(resp, "Alice")
        self.assertNotContains(resp, "Carol")
        resp = self.client.get(reverse("students:list"), {"cls": self.class2.pk})
        self.assertContains(resp, "Carol")
        self.assertNotContains(resp, "Alice")


class StatusTests(StudentTestBase):
    def test_transfer_via_view(self):
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:status", args=[s.pk]), {
            "new_status": "transferred", "effective_date": "2026-09-01", "reason": "Moved city",
        })
        self.assertEqual(resp.status_code, 302)
        s.refresh_from_db()
        self.assertEqual(s.status, "transferred")
        self.assertEqual(StatusHistory.all_objects.filter(student=s).count(), 2)

    def test_reason_required(self):
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:status", args=[s.pk]), {
            "new_status": "withdrawn", "effective_date": "2026-09-01", "reason": "",
        })
        self.assertEqual(resp.status_code, 200)
        s.refresh_from_db()
        self.assertEqual(s.status, "enrolled")

    def test_terminal_status_cannot_change(self):
        s = make_student(self.a, self.class1, self.sec1)
        services.change_status(student=s, new_status="transferred", reason="Left", user=None)
        with self.assertRaises(services.StudentServiceError):
            services.change_status(student=s, new_status="enrolled", reason="Back", user=None)

    def test_alumni_is_terminal(self):
        s = make_student(self.a, self.class1, self.sec1)
        services.change_status(student=s, new_status="alumni", reason="Graduated", user=None)
        with self.assertRaises(services.StudentServiceError):
            services.change_status(student=s, new_status="enrolled", reason="x", user=None)

    def test_teacher_cannot_change_status(self):
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("students:status", args=[s.pk])).status_code, 403)

    def test_readmission_respects_capacity(self):
        s1 = make_student(self.a, self.class1, self.sec1, first="One")
        s2 = make_student(self.a, self.class1, self.sec1, first="Two")
        services.change_status(student=s2, new_status="withdrawn", reason="Left", user=None)
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_students=1)
        s2 = Student.all_objects.get(pk=s2.pk)
        with self.assertRaises(services.StudentServiceError):
            services.change_status(student=s2, new_status="enrolled", reason="Back", user=None)
        self.assertEqual(Student.all_objects.get(pk=s2.pk).status, "withdrawn")
        self.assertEqual(Student.all_objects.get(pk=s1.pk).status, "enrolled")

    def test_suspended_to_enrolled_not_blocked_by_capacity(self):
        s = make_student(self.a, self.class1, self.sec1)
        services.change_status(student=s, new_status="suspended", reason="Discipline", user=None)
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_students=1)
        s = Student.all_objects.get(pk=s.pk)
        services.change_status(student=s, new_status="enrolled", reason="Reinstated", user=None)
        self.assertEqual(Student.all_objects.get(pk=s.pk).status, "enrolled")


class GuardianTests(StudentTestBase):
    GUARDIAN = {"name": "Mr Sharma", "relation": "father", "phone": "9111111111",
                "email": "", "occupation": "", "is_primary": "on"}

    def test_siblings_share_guardian(self):
        s1 = make_student(self.a, self.class1, self.sec1, first="One")
        s2 = make_student(self.a, self.class1, self.sec1, first="Two")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:guardian_add", args=[s1.pk]), self.GUARDIAN)
        self.client.post(reverse("students:guardian_add", args=[s2.pk]), self.GUARDIAN)
        self.assertEqual(Guardian.all_objects.filter(school=self.a).count(), 1)
        self.assertEqual(StudentGuardian.all_objects.filter(school=self.a).count(), 2)

    def test_primary_moves(self):
        s = make_student(self.a, self.class1, self.sec1)
        l1 = services.add_guardian(s, name="G1", relation="father", phone="9111111111", is_primary=True)
        l2 = services.add_guardian(s, name="G2", relation="mother", phone="9222222222", is_primary=True)
        l1.refresh_from_db()
        l2.refresh_from_db()
        self.assertFalse(l1.is_primary)
        self.assertTrue(l2.is_primary)

    def test_invalid_phone_rejected(self):
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        data = dict(self.GUARDIAN, phone="123")
        resp = self.client.post(reverse("students:guardian_add", args=[s.pk]), data)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Guardian.all_objects.count(), 0)

    def test_same_phone_in_other_school_is_separate_guardian(self):
        s_a = make_student(self.a, self.class1, self.sec1)
        s_b = make_student(self.b, self.class_b, self.sec_b)
        services.add_guardian(s_a, name="G", relation="father", phone="9111111111")
        services.add_guardian(s_b, name="G", relation="father", phone="9111111111")
        self.assertEqual(Guardian.all_objects.filter(phone="9111111111").count(), 2)

    def test_unlink(self):
        s = make_student(self.a, self.class1, self.sec1)
        link = services.add_guardian(s, name="G", relation="father", phone="9111111111")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:guardian_remove", args=[link.pk]))
        self.assertFalse(StudentGuardian.all_objects.filter(pk=link.pk).exists())

    def test_create_login_service(self):
        s = make_student(self.a, self.class1, self.sec1)
        link = services.add_guardian(s, name="G", relation="father", phone="9222222222")
        user, password = services.create_guardian_login(link.guardian)
        self.assertEqual(user.school_id, self.a.pk)
        self.assertEqual(user.role.code, "parent")
        self.assertEqual(authenticate(username=user.username, password=password), user)
        self.assertEqual(authenticate(username="9222222222", password=password), user)
        link.guardian.refresh_from_db()
        self.assertEqual(link.guardian.user_id, user.pk)
        with self.assertRaises(services.StudentServiceError):
            services.create_guardian_login(link.guardian)

    def test_create_login_view_shows_credentials_once(self):
        s = make_student(self.a, self.class1, self.sec1)
        link = services.add_guardian(s, name="G", relation="father", phone="9333333333")
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:guardian_create_login", args=[link.guardian.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "p9333333333")

    def test_teacher_cannot_create_login(self):
        s = make_student(self.a, self.class1, self.sec1)
        link = services.add_guardian(s, name="G", relation="father", phone="9333333333")
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("students:guardian_create_login", args=[link.guardian.pk]))
        self.assertEqual(resp.status_code, 403)


class PortalTests(StudentTestBase):
    def test_parent_sees_only_own_children(self):
        mine1 = make_student(self.a, self.class1, self.sec1, first="Mine1")
        mine2 = make_student(self.a, self.class1, self.sec1, first="Mine2")
        other = make_student(self.a, self.class1, self.sec1, first="Other")
        link = services.add_guardian(mine1, name="P", relation="mother", phone="9444444444")
        services.add_guardian(mine2, name="P", relation="mother", phone="9444444444")
        services.add_guardian(other, name="Q", relation="father", phone="9555555555")
        user, _pw = services.create_guardian_login(link.guardian)

        self.client.force_login(user)
        resp = self.client.get(reverse("students:portal_children"))
        self.assertContains(resp, "Mine1")
        self.assertContains(resp, "Mine2")
        self.assertNotContains(resp, "Other")
        self.assertEqual(self.client.get(reverse("students:portal_child", args=[mine2.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("students:portal_child", args=[other.pk])).status_code, 404)

    def test_parent_cannot_open_staff_pages(self):
        s = make_student(self.a, self.class1, self.sec1)
        link = services.add_guardian(s, name="P", relation="mother", phone="9444444444")
        user, _pw = services.create_guardian_login(link.guardian)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("students:list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:detail", args=[s.pk])).status_code, 403)

    def test_teacher_has_no_portal(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("students:portal_children")).status_code, 403)


class ApplicationTests(StudentTestBase):
    def app_data(self):
        return {
            "applicant_first_name": "Neha", "applicant_last_name": "Rao",
            "date_of_birth": "2019-02-02", "gender": "F", "class_applied": self.class1.pk,
            "guardian_name": "Mr Rao", "guardian_relation": "father",
            "guardian_phone": "9333333333", "guardian_email": "",
            "previous_school": "", "notes": "",
        }

    def test_create_and_status_flow(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:application_create"), self.app_data())
        app = AdmissionApplication.all_objects.get(school=self.a)
        self.assertEqual(app.status, "new")
        self.client.post(reverse("students:application_status", args=[app.pk]), {"status": "accepted"})
        app.refresh_from_db()
        self.assertEqual(app.status, "accepted")

    def test_invalid_status_value_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:application_create"), self.app_data())
        app = AdmissionApplication.all_objects.get(school=self.a)
        self.client.post(reverse("students:application_status", args=[app.pk]), {"status": "enrolled"})
        app.refresh_from_db()
        self.assertEqual(app.status, "new")

    def test_convert_requires_accepted(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:application_create"), self.app_data())
        app = AdmissionApplication.all_objects.get(school=self.a)
        resp = self.client.post(
            reverse("students:application_convert", args=[app.pk]), {"section": self.sec1.pk}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Student.all_objects.count(), 0)

    def test_convert_creates_student_and_guardian(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:application_create"), self.app_data())
        app = AdmissionApplication.all_objects.get(school=self.a)
        self.client.post(reverse("students:application_status", args=[app.pk]), {"status": "accepted"})
        resp = self.client.post(
            reverse("students:application_convert", args=[app.pk]),
            {"section": self.sec1.pk, "roll_number": ""},
        )
        self.assertEqual(resp.status_code, 302)
        app.refresh_from_db()
        self.assertEqual(app.status, "enrolled")
        self.assertIsNotNone(app.student_id)
        student = Student.all_objects.get(pk=app.student_id)
        self.assertEqual(student.first_name, "Neha")
        self.assertEqual(StudentGuardian.all_objects.filter(student=student, is_primary=True).count(), 1)
        self.assertEqual(Enrollment.all_objects.get(student=student).school_class_id, self.class1.pk)

    def test_convert_wrong_section_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("students:application_create"), self.app_data())
        app = AdmissionApplication.all_objects.get(school=self.a)
        self.client.post(reverse("students:application_status", args=[app.pk]), {"status": "accepted"})
        resp = self.client.post(
            reverse("students:application_convert", args=[app.pk]), {"section": self.sec2.pk}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Student.all_objects.count(), 0)

    def test_application_other_school_404(self):
        app = AdmissionApplication.all_objects.create(
            school=self.b, applicant_first_name="X", date_of_birth=date(2019, 1, 1), gender="M",
            class_applied=self.class_b, guardian_name="G", guardian_phone="9666666666",
        )
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:application_status", args=[app.pk]), {"status": "review"})
        self.assertEqual(resp.status_code, 404)

    def test_teacher_cannot_view_applications(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("students:application_list")).status_code, 403)


class PromotionTests(StudentTestBase):
    def test_promote_and_idempotent(self):
        session2 = AcademicSession.all_objects.create(
            school=self.a, name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
        )
        s = make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        data = {
            "from_session": self.session_a.pk, "from_class": self.class1.pk,
            "to_session": session2.pk, "to_class": self.class2.pk, "to_section": self.sec2.pk,
        }
        resp = self.client.post(reverse("students:promote"), data)
        self.assertEqual(resp.status_code, 302)
        e = Enrollment.all_objects.get(student=s, session=session2)
        self.assertEqual(e.school_class_id, self.class2.pk)
        self.client.post(reverse("students:promote"), data)
        self.assertEqual(Enrollment.all_objects.filter(student=s, session=session2).count(), 1)
        self.assertEqual(Enrollment.all_objects.filter(student=s).count(), 2)

    def test_only_enrolled_students_promoted(self):
        session2 = AcademicSession.all_objects.create(
            school=self.a, name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
        )
        s = make_student(self.a, self.class1, self.sec1)
        services.change_status(student=s, new_status="suspended", reason="x", user=None)
        created, _skipped = services.promote_students(
            school=self.a, from_session=self.session_a, from_class=self.class1,
            to_session=session2, to_class=self.class2, to_section=self.sec2,
        )
        self.assertEqual(created, 0)

    def test_same_session_rejected(self):
        with self.assertRaises(services.StudentServiceError):
            services.promote_students(
                school=self.a, from_session=self.session_a, from_class=self.class1,
                to_session=self.session_a, to_class=self.class2, to_section=self.sec2,
            )

    def test_promote_form_rejects_other_school_class(self):
        session2 = AcademicSession.all_objects.create(
            school=self.a, name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
        )
        make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("students:promote"), {
            "from_session": self.session_a.pk, "from_class": self.class1.pk,
            "to_session": session2.pk, "to_class": self.class_b.pk, "to_section": self.sec_b.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Enrollment.all_objects.filter(session=session2).count(), 0)