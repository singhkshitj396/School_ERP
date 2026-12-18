from datetime import timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.hr.models import StaffProfile
from apps.hr.tests import HRBase
from apps.students.models import Enrollment, Guardian, Student, StudentGuardian
from apps.tenants.models import AcademicSession, SubscriptionPlan

from .models import ImportBatch

S_HEADER = ("first_name,last_name,date_of_birth,gender,class,section,roll_number,admission_no,"
            "admission_date,blood_group,address,guardian_name,guardian_relation,guardian_phone,"
            "guardian_email")
T_HEADER = "employee_code,first_name,last_name,username,email,phone,role,designation,department,joining_date"


def srow(first="Asha", last="Verma", dob="2016-05-20", gender="F", cls="Class 1", sec="A",
         roll="1", adm="", adm_date="", blood="", addr="", gname="Rajesh", grel="father",
         gphone="9876543210", gemail=""):
    return ",".join([first, last, dob, gender, cls, sec, roll, adm, adm_date, blood, addr,
                     gname, grel, gphone, gemail])


def trow(code="E10", first="Meena", last="Rao", username="meena", email="", phone="",
         role="teacher", desig="Teacher", dept="Science", joined="2025-04-01"):
    return ",".join([code, first, last, username, email, phone, role, desig, dept, joined])


def csv_file(header, rows, name="data.csv"):
    return SimpleUploadedFile(name, "\n".join([header] + rows).encode("utf-8"), content_type="text/csv")


class StudentImportBase(erp_testkit.BaseERPTest):
    def upload(self, rows, header=S_HEADER, kind="students", name="data.csv"):
        return self.client.post(reverse("imports:upload", args=[kind]),
                                {"file": csv_file(header, rows, name)})

    def latest(self):
        return ImportBatch.all_objects.latest("id")

    def run_import(self, rows, **kw):
        self.client.force_login(self.admin_a)
        self.upload(rows, **kw)
        batch = self.latest()
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        batch.refresh_from_db()
        return batch


class StudentImportTests(StudentImportBase):
    def test_upload_creates_pending_batch_and_saves_nothing(self):
        self.client.force_login(self.admin_a)
        resp = self.upload([srow(), srow(first="Ben", gphone="9876543211")])
        batch = self.latest()
        self.assertRedirects(resp, reverse("imports:batch", args=[batch.pk]))
        self.assertEqual((batch.status, batch.row_count), ("pending", 2))
        self.assertEqual(Student.all_objects.count(), 0)
        page = self.client.get(reverse("imports:batch", args=[batch.pk]))
        self.assertEqual(page.context["counts"], {"ok": 2, "skip": 0, "error": 0})

    def test_confirm_creates_students_enrollments_and_guardians(self):
        batch = self.run_import([srow(), srow(first="Ben", gphone="9876543211", cls="Class 2", roll="3")])
        self.assertEqual(Student.all_objects.count(), 2)
        asha = Student.all_objects.get(first_name="Asha")
        self.assertEqual(asha.admission_no, "ADM00001")
        self.assertEqual((asha.gender, str(asha.date_of_birth)), ("F", "2016-05-20"))
        enrollment = Enrollment.all_objects.get(student=asha)
        self.assertEqual((enrollment.school_class_id, enrollment.section_id, enrollment.roll_number,
                          enrollment.session_id), (self.class1.pk, self.sec1.pk, 1, self.session_a.pk))
        link = StudentGuardian.all_objects.get(student=asha)
        self.assertEqual((link.is_primary, link.relation, link.guardian.phone), (True, "father", "9876543210"))
        self.assertEqual((batch.status, batch.rows, batch.result["created"]), ("done", [], 2))
        entry = AuditLog.objects.get(action="IMPORT_STUDENTS")
        self.assertEqual(entry.metadata["created"], 2)
        self.assertNotIn("Asha", entry.message)

    def test_row_errors_are_reported_and_valid_rows_still_import(self):
        rows = [
            srow(first="Good"),
            srow(first="B1", cls="Nope"),
            srow(first="B2", dob="31/02/2016"),
            srow(first="B3", gender="X"),
            srow(first="B4", sec="Z"),
            srow(first="B5", dob="2999-01-01"),
            srow(first=""),
            srow(first="B7", gphone="123"),
            srow(first="B8", gphone="", gname="Name"),
        ]
        self.client.force_login(self.admin_a)
        self.upload(rows)
        batch = self.latest()
        page = self.client.get(reverse("imports:batch", args=[batch.pk]))
        self.assertEqual(page.context["counts"], {"ok": 1, "skip": 0, "error": 8})
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.assertEqual(list(Student.all_objects.values_list("first_name", flat=True)), ["Good"])

    def test_dd_mm_yyyy_dates_and_gender_words(self):
        self.run_import([srow(dob="20/05/2016", gender="female")])
        student = Student.all_objects.get()
        self.assertEqual((str(student.date_of_birth), student.gender), ("2016-05-20", "F"))

    def test_roll_number_rules(self):
        self.client.force_login(self.admin_a)
        self.upload([srow(first="A", roll="0"), srow(first="B", roll="x"), srow(first="C", roll="")])
        page = self.client.get(reverse("imports:batch", args=[self.latest().pk]))
        self.assertEqual(page.context["counts"], {"ok": 1, "skip": 0, "error": 2})

    def test_duplicates_are_skipped_and_admission_numbers_checked(self):
        erp_testkit.make_student(self.a, self.class1, self.sec1, first="Asha")  # Asha Pupil, 2018-01-01
        rows = [
            srow(first="Asha", last="Pupil", dob="2018-01-01"),   # existing person: skip
            srow(first="Zed", last="One", adm="adm00001"),        # existing admission no: error
            srow(first="Dup", last="Two"), srow(first="Dup", last="Two"),   # second: skip
            srow(first="P", last="One", adm="X1"), srow(first="Q", last="Two", adm="x1"),  # second: error
        ]
        self.client.force_login(self.admin_a)
        self.upload(rows)
        page = self.client.get(reverse("imports:batch", args=[self.latest().pk]))
        self.assertEqual(page.context["counts"], {"ok": 2, "skip": 2, "error": 2})

    def test_siblings_share_one_guardian(self):
        self.run_import([srow(first="One"), srow(first="Two", dob="2014-01-01")])
        self.assertEqual(Guardian.all_objects.filter(school=self.a).count(), 1)
        self.assertEqual(StudentGuardian.all_objects.count(), 2)

    def test_student_without_guardian_is_fine(self):
        self.run_import([srow(gname="", grel="", gphone="")])
        self.assertEqual(Student.all_objects.count(), 1)
        self.assertEqual(Guardian.all_objects.count(), 0)

    def test_other_school_class_does_not_match(self):
        self.client.force_login(self.admin_a)
        self.upload([srow(cls="B-Class")])
        page = self.client.get(reverse("imports:batch", args=[self.latest().pk]))
        self.assertEqual(page.context["counts"]["error"], 1)

    def test_plan_limit_applies_in_preview_and_import(self):
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_students=1)
        self.client.force_login(self.admin_a)
        self.upload([srow(first="One"), srow(first="Two", dob="2014-01-01")])
        batch = self.latest()
        page = self.client.get(reverse("imports:batch", args=[batch.pk]))
        self.assertEqual(page.context["counts"], {"ok": 1, "skip": 0, "error": 1})
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.assertEqual(Student.all_objects.count(), 1)

    def test_confirm_twice_does_not_import_twice(self):
        self.client.force_login(self.admin_a)
        self.upload([srow()])
        batch = self.latest()
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.assertEqual(Student.all_objects.count(), 1)

    def test_expired_batch_cannot_be_confirmed(self):
        self.client.force_login(self.admin_a)
        self.upload([srow()])
        batch = self.latest()
        ImportBatch.all_objects.filter(pk=batch.pk).update(created_at=timezone.now() - timedelta(hours=25))
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual((batch.status, Student.all_objects.count()), ("pending", 0))

    def test_cancel_deletes_data_and_blocks_confirm(self):
        self.client.force_login(self.admin_a)
        self.upload([srow()])
        batch = self.latest()
        self.client.post(reverse("imports:cancel", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual((batch.status, batch.rows), ("cancelled", []))
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.assertEqual(Student.all_objects.count(), 0)

    def test_no_current_session(self):
        AcademicSession.all_objects.filter(school=self.a).update(is_current=False)
        self.client.force_login(self.admin_a)
        self.upload([srow()])
        self.assertEqual(ImportBatch.all_objects.count(), 0)

    def test_bad_files_are_rejected(self):
        self.client.force_login(self.admin_a)
        url = reverse("imports:upload", args=["students"])
        cases = [
            ("wrong extension", lambda: self.upload([srow()], name="data.txt")),
            ("missing column", lambda: self.upload([srow()], header=S_HEADER.replace("gender,", ""))),
            ("not utf-8", lambda: self.client.post(url, {"file": SimpleUploadedFile("a.csv", b"first_name\xff\xfe,x\n1,2")})),
            ("header only", lambda: self.upload([])),
            ("no file", lambda: self.client.post(url, {})),
        ]
        for label, action in cases:
            with self.subTest(case=label):
                self.assertEqual(action().status_code, 302)
        with mock.patch("apps.imports.services.MAX_ROWS", 1):
            self.upload([srow(first="A"), srow(first="B")])
        with mock.patch("apps.imports.services.MAX_BYTES", 10):
            self.upload([srow()])
        self.assertEqual(ImportBatch.all_objects.count(), 0)

    def test_unknown_columns_are_ignored_and_blank_lines_skipped(self):
        self.client.force_login(self.admin_a)
        self.upload([srow() + ",ignored", ",,,,,,,,,,,,,,,"], header=S_HEADER + ",foo")
        self.assertEqual(self.latest().row_count, 1)

    def test_sample_download(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("imports:sample", args=["students"]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("first_name", resp.content.decode("utf-8-sig"))
        self.assertEqual(self.client.get(reverse("imports:sample", args=["bogus"])).status_code, 404)


class ImportPermissionTests(StudentImportBase):
    def test_permissions(self):
        for user in (self.teacher_a,):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("imports:home")).status_code, 403)
            self.assertEqual(self.upload([srow()]).status_code, 403)
            self.assertEqual(self.client.get(reverse("imports:sample", args=["students"])).status_code, 403)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("imports:home")).status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("imports:home")).status_code, 302)
        self.assertEqual(ImportBatch.all_objects.count(), 0)

    def test_batches_are_private_to_the_uploader_and_school(self):
        self.client.force_login(self.admin_a)
        self.upload([srow()])
        batch = self.latest()
        role = Role.all_objects.create(
            school=self.a, name="Importer", code="importer", permissions=["imports.students"])
        other = User.objects.create_user("imp", "imp@example.com", erp_testkit.PW, school=self.a, role=role)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("imports:batch", args=[batch.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("imports:confirm", args=[batch.pk])).status_code, 404)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(reverse("imports:batch", args=[batch.pk])).status_code, 404)

    def test_students_permission_does_not_allow_staff_import(self):
        role = Role.all_objects.create(
            school=self.a, name="Importer", code="importer", permissions=["imports.students"])
        user = User.objects.create_user("imp", "imp@example.com", erp_testkit.PW, school=self.a, role=role)
        self.client.force_login(user)
        self.assertEqual(self.upload([trow()], header=T_HEADER, kind="staff").status_code, 403)
        self.assertEqual(self.client.get(reverse("imports:home")).status_code, 200)


class StaffImportTests(HRBase):
    def upload(self, rows):
        return self.client.post(reverse("imports:upload", args=["staff"]),
                                {"file": csv_file(T_HEADER, rows)})

    def run_import(self, rows):
        self.client.force_login(self.admin_a)
        self.upload(rows)
        batch = ImportBatch.all_objects.latest("id")
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        batch.refresh_from_db()
        return batch

    def counts(self, rows):
        self.client.force_login(self.admin_a)
        self.upload(rows)
        page = self.client.get(reverse("imports:batch", args=[ImportBatch.all_objects.latest("id").pk]))
        return page.context["counts"]

    def test_creates_login_without_password_and_profile(self):
        batch = self.run_import([trow(email="meena@example.com", phone="9876500001")])
        user = User.objects.get(username="meena")
        self.assertEqual((user.school_id, user.role.code, user.email, user.phone),
                         (self.a.pk, "teacher", "meena@example.com", "9876500001"))
        self.assertFalse(user.has_usable_password())
        self.assertEqual((user.is_staff, user.is_superuser, user.is_active), (False, False, True))
        profile = StaffProfile.all_objects.get(user=user)
        self.assertEqual((profile.employee_code, str(profile.joining_date), profile.designation,
                          profile.department, profile.basic_salary), ("E10", "2025-04-01", "Teacher", "Science", 0))
        self.assertEqual((batch.status, batch.result["created"], batch.rows), ("done", 1, []))
        self.assertEqual(AuditLog.objects.get(action="IMPORT_STAFF").metadata["created"], 1)

    def test_validation_errors(self):
        rows = [
            trow(code="E20", username="usera"),                          # good
            trow(code="E21", username="Teacher_A"),                      # username exists
            trow(code="E22", username="userc", email="ACC@example.com"),  # email exists
            trow(code="E23", username="userd", role="school_admin"),
            trow(code="E24", username="usere", role="parent"),
            trow(code="E25", username="userf", role="nope"),
            trow(code="e1", username="userg"),                           # code exists
            trow(code="E27", username="userh", joined=""),
            trow(code="E28", username="useri", phone="12"),
            trow(code="E29", username="usera"),                          # same username in file
            trow(code="E20", username="userj"),                          # same code in file
        ]
        self.assertEqual(self.counts(rows), {"ok": 1, "skip": 0, "error": 10})
        batch = ImportBatch.all_objects.latest("id")
        self.client.post(reverse("imports:confirm", args=[batch.pk]))
        self.assertTrue(User.objects.filter(username="usera").exists())
        self.assertEqual(User.objects.filter(school=self.a, username__startswith="user").count(), 1)

    def test_other_school_role_is_not_available(self):
        Role.all_objects.create(school=self.b, name="B only", code="bonly", permissions=[])
        self.assertEqual(self.counts([trow(role="bonly")]), {"ok": 0, "skip": 0, "error": 1})

    def test_role_matches_by_name_or_code_case_insensitively(self):
        rows = [trow(code="E31", username="u1", role="Teacher"), trow(code="E32", username="u2", role="TEACHER")]
        self.assertEqual(self.counts(rows), {"ok": 2, "skip": 0, "error": 0})

    def test_phone_conflicts(self):
        User.objects.create_user("holder", password="Pass@12345", school=self.a, phone="9876500002")
        rows = [
            trow(code="E41", username="p1", phone="+919876500002"),   # exists (other format)
            trow(code="E42", username="p2", phone="9876500003"),
            trow(code="E43", username="p3", phone="+919876500003"),   # same as previous row
        ]
        self.assertEqual(self.counts(rows), {"ok": 1, "skip": 0, "error": 2})

    def test_blank_email_and_phone_allowed_for_several_people(self):
        self.run_import([trow(code="E51", username="b1"), trow(code="E52", username="b2")])
        self.assertEqual(User.objects.filter(username__in=["b1", "b2"], phone__isnull=True).count(), 2)

    def test_plan_staff_limit(self):
        SubscriptionPlan.objects.filter(pk=self.plan.pk).update(max_staff=2)  # teacher_a already counts
        self.assertEqual(self.counts([trow(code="E61", username="l1"), trow(code="E62", username="l2")]),
                         {"ok": 1, "skip": 0, "error": 1})

    def test_permissions(self):
        for user in (self.teacher_a, self.principal, self.accountant):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.upload([trow()]).status_code, 403)
        self.assertEqual(ImportBatch.all_objects.count(), 0)