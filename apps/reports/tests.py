from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.urls import reverse

from apps.academics.models import Section
from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.attendance.models import StudentAttendanceMark
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.fees.models import Invoice
from apps.hostel import services as hostel_services
from apps.hostel.models import Allocation, Hostel, Room
from apps.idcards import services as card_services
from apps.idcards.models import IDCard
from apps.library import services as library_services
from apps.library.models import Book
from apps.students import services as student_services
from apps.students.models import Student
from apps.tenants.models import AcademicSession
from apps.transport import services as transport_services
from apps.transport.models import Route, Stop, StudentTransport, Vehicle

from . import services

D = lambda day: date(2026, 6, day)


class ReportBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make = erp_testkit.make_student
        cls.principal = User.objects.create_user(
            "pr", "pr@example.com", erp_testkit.PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))
        cls.s1 = make(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s3 = make(cls.a, cls.class1, cls.sec1, first="Cara", roll=3)
        cls.other = make(cls.a, cls.class2, cls.sec2, first="Dev", roll=1)
        cls.s_b = make(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def mark(self, student, day, status, school=None):
        return StudentAttendanceMark.all_objects.create(
            school=school or self.a, student=student, date=day, status=status, marked_by=self.teacher_a)

    def fill(self):
        for day in (8, 9, 10):
            self.mark(self.s1, D(day), "present")
        self.mark(self.s1, D(11), "late")
        self.mark(self.s1, D(12), "absent")
        self.mark(self.s2, D(8), "present")
        self.mark(self.s2, D(9), "absent")
        self.mark(self.s2, D(9), "present")          # correction: the latest mark wins
        self.mark(self.s2, D(10), "leave")
        self.mark(self.s2, D(12), "absent")
        self.mark(self.s3, D(8), "present")
        self.mark(self.s3, D(9), "present")
        self.mark(self.other, D(8), "absent")
        self.mark(self.s_b, D(8), "present", school=self.b)
        self.mark(self.s1, date(2026, 5, 30), "absent")   # another month


class RegisterTests(ReportBase):
    def register(self, section=None):
        return services.class_register(self.a, section or self.sec1, D(1), D(30), 75)

    def test_counts_percentages_and_corrections(self):
        self.fill()
        data = self.register()
        self.assertEqual(data["days_taken"], 5)
        rows = {r["name"]: r for r in data["rows"]}
        self.assertEqual([r["name"] for r in data["rows"]], ["Asha Pupil", "Ben Pupil", "Cara Pupil"])
        asha, ben, cara = rows["Asha Pupil"], rows["Ben Pupil"], rows["Cara Pupil"]
        self.assertEqual((asha["present"], asha["late"], asha["absent"], asha["leave"], asha["not_marked"], asha["pct"]),
                         (3, 1, 1, 0, 0, 80.0))
        self.assertEqual((ben["present"], ben["absent"], ben["leave"], ben["not_marked"], ben["pct"]),
                         (2, 1, 1, 1, 66.7))
        self.assertEqual((cara["present"], cara["not_marked"], cara["pct"]), (2, 3, 100.0))
        self.assertEqual([r["low"] for r in data["rows"]], [False, True, False])

    def test_no_marks_and_scope(self):
        data = self.register()
        self.assertEqual((data["days_taken"], [r["pct"] for r in data["rows"]]), (0, [None, None, None]))
        self.fill()
        self.assertEqual([r["name"] for r in self.register(self.sec2)["rows"]], ["Dev Pupil"])
        student_services.change_status(student=self.s3, new_status="withdrawn", reason="x", user=None)
        self.assertEqual([r["name"] for r in self.register()["rows"]], ["Asha Pupil", "Ben Pupil"])

    def test_month_bounds(self):
        self.assertEqual(services.month_bounds(2026, 2), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(services.month_bounds(2028, 2)[1], date(2028, 2, 29))

    def test_view_export_and_access(self):
        self.fill()
        url = reverse("reports:attendance_register")
        self.client.force_login(self.principal)
        resp = self.client.get(url, {"section": self.sec1.pk, "month": "2026-06"})
        self.assertEqual([r["name"] for r in resp.context["data"]["rows"]], ["Asha Pupil", "Ben Pupil", "Cara Pupil"])
        csv = self.client.get(url, {"section": self.sec1.pk, "month": "2026-06", "fmt": "csv"})
        self.assertTrue(csv["Content-Type"].startswith("text/csv"))
        text = csv.content.decode("utf-8-sig")
        self.assertIn("Attendance %", text)
        self.assertIn("Asha Pupil", text)
        self.assertIn("attendance_Class-1-A_2026-06.csv", csv["Content-Disposition"])
        xlsx = self.client.get(url, {"section": self.sec1.pk, "month": "2026-06", "fmt": "xlsx"})
        self.assertEqual(xlsx.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action="REPORT_EXPORTED").exists())
        self.assertEqual(self.client.get(url, {"month": "garbage"}).status_code, 200)
        self.assertEqual(self.client.get(url, {"section": self.sec_b.pk}).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


class LowAttendanceTests(ReportBase):
    def low(self, **extra):
        kwargs = dict(start=D(1), end=D(30), threshold=75, min_days=3)
        kwargs.update(extra)
        return [r["name"] for r in services.low_attendance(self.a, **kwargs)]

    def test_threshold_minimum_days_class_and_order(self):
        self.fill()
        self.assertEqual(self.low(), ["Ben Pupil"])
        self.assertEqual(self.low(threshold=90), ["Ben Pupil", "Asha Pupil"])
        self.assertEqual(self.low(min_days=1), ["Dev Pupil", "Ben Pupil"])
        self.assertEqual(self.low(min_days=1, class_id=self.class2.pk), ["Dev Pupil"])
        self.assertNotIn("Bob Pupil", self.low(min_days=1, threshold=100))

    def test_primary_guardian_is_attached(self):
        self.fill()
        student_services.add_guardian(self.s2, name="Mr Ben", relation="father", phone="9111111111", is_primary=True)
        row = services.low_attendance(self.a, D(1), D(30), 75, 3)[0]
        self.assertEqual((row["guardian_name"], row["guardian_phone"], row["class_label"]),
                         ("Mr Ben", "9111111111", "Class 1-A"))

    def test_view_export_and_access(self):
        self.fill()
        url = reverse("reports:low_attendance")
        self.client.force_login(self.principal)
        params = {"start": "2026-06-01", "end": "2026-06-30", "threshold": "75", "min_days": "3"}
        self.assertEqual([r["name"] for r in self.client.get(url, params).context["rows"]], ["Ben Pupil"])
        csv = self.client.get(url, dict(params, fmt="csv")).content.decode("utf-8-sig")
        self.assertIn("Guardian phone", csv)
        self.assertIn("Ben Pupil", csv)
        junk = self.client.get(url, {"start": "x", "end": "y", "threshold": "999", "min_days": "-4"})
        self.assertEqual((junk.status_code, junk.context["threshold"], junk.context["min_days"]), (200, 75, 5))
        self.assertEqual(self.client.get(url, {"cls": self.class_b.pk}).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(url).status_code, 403)


class GraduationBase(ReportBase):
    def grad(self, **extra):
        kwargs = dict(school=self.a, school_class=self.class1, reason="Completed Class 1", cleanup=True,
                      user=self.admin_a)
        kwargs.update(extra)
        return services.graduate_class(**kwargs)

    def status(self, student):
        return Student.all_objects.get(pk=student.pk).status

    def links(self):
        hostel = Hostel.all_objects.create(school=self.a, name="Block", kind="mixed")
        room = Room.all_objects.create(school=self.a, hostel=hostel, number="1", capacity=5)
        hostel_services.allocate_student(school=self.a, admission_no=self.s1.admission_no, room=room, by=self.admin_a)
        vehicle = Vehicle.all_objects.create(school=self.a, reg_no="UP1", capacity=5)
        route = Route.all_objects.create(school=self.a, name="R", vehicle=vehicle)
        stop = Stop.all_objects.create(school=self.a, route=route, name="S", order=1)
        transport_services.assign_student(school=self.a, admission_no=self.s2.admission_no, stop=stop)
        return card_services.issue_card(school=self.a, kind="student", person=self.s3, by=self.admin_a)


class GraduationServiceTests(GraduationBase):
    def test_class_becomes_alumni_and_nothing_else_changes(self):
        section_b = Section.all_objects.create(school=self.a, school_class=self.class1, name="B")
        extra = erp_testkit.make_student(self.a, self.class1, section_b, first="Esha", roll=1)
        result = self.grad()
        self.assertEqual((result["graduated"], result["failed"]), (4, []))
        for student in (self.s1, self.s2, self.s3, extra):
            self.assertEqual(self.status(student), "alumni")
        self.assertEqual((self.status(self.other), self.status(self.s_b)), ("enrolled", "enrolled"))

    def test_cleanup_vacates_removes_and_revokes(self):
        card = self.links()
        result = self.grad()
        self.assertEqual((result["hostel"], result["transport"], result["cards"]), (1, 1, 1))
        self.assertIsNotNone(Allocation.all_objects.get(student=self.s1).end_date)
        self.assertFalse(StudentTransport.all_objects.exists())
        card.refresh_from_db()
        self.assertIsNotNone(card.revoked_at)

    def test_without_cleanup_links_stay(self):
        card = self.links()
        self.grad(cleanup=False)
        self.assertIsNone(Allocation.all_objects.get(student=self.s1).end_date)
        self.assertTrue(StudentTransport.all_objects.exists())
        card.refresh_from_db()
        self.assertIsNone(card.revoked_at)

    def test_one_failure_does_not_stop_the_rest_or_half_clean_a_student(self):
        self.links()
        real = student_services.change_status

        def flaky(*, student, **kwargs):
            if student.pk == self.s2.pk:
                raise student_services.StudentServiceError("not allowed")
            return real(student=student, **kwargs)

        with mock.patch.object(student_services, "change_status", side_effect=flaky):
            result = self.grad()
        self.assertEqual((result["graduated"], result["failed"]), (2, [("Ben Pupil", "not allowed")]))
        self.assertEqual((self.status(self.s2), self.status(self.s1)), ("enrolled", "alumni"))
        self.assertTrue(StudentTransport.all_objects.filter(student=self.s2).exists())

    def test_validation(self):
        with self.assertRaises(services.ReportError):
            self.grad(reason=" ")
        AcademicSession.all_objects.filter(school=self.a).update(is_current=False)
        for call in (self.grad, lambda: services.preview_graduation(self.a, self.class1)):
            with self.assertRaises(services.ReportError):
                call()

    def test_preview_counts_and_warnings(self):
        self.links()
        book = Book.all_objects.create(school=self.a, title="T")
        copy = library_services.add_copies(book, 1)[0]
        library_services.issue_book(school=self.a, accession_no=copy.accession_no, kind="student",
                                    ident=self.s1.admission_no, by=self.admin_a)
        Invoice.all_objects.create(
            school=self.a, student=self.s2, session=self.session_a, invoice_no="INV-T1", title="T",
            issue_date=att.local_today(self.a), due_date=att.local_today(self.a), total_amount=Decimal("100"),
            status="unpaid")
        self.assertEqual(services.preview_graduation(self.a, self.class1),
                         {"students": 3, "loans": 1, "unpaid": 1, "hostel": 1, "transport": 1})
        self.assertEqual(services.class_counts(self.a), {self.class1.pk: 3, self.class2.pk: 1})


class GraduationViewTests(GraduationBase):
    def post(self, **extra):
        data = {"cls": self.class1.pk, "reason": "Completed Class 1", "confirm": "Class 1", "cleanup": "on"}
        data.update(extra)
        return self.client.post(reverse("reports:graduate_run"), data)

    def test_page_and_run(self):
        self.client.force_login(self.admin_a)
        page = self.client.get(reverse("reports:graduate"), {"cls": self.class1.pk})
        self.assertEqual(page.context["preview"]["students"], 3)
        self.assertContains(page, "Type the class name")
        self.assertEqual(self.post(confirm="wrong").status_code, 302)
        self.assertEqual(self.post(reason="x").status_code, 302)
        self.assertEqual(self.status(self.s1), "enrolled")
        resp = self.post(confirm=" class 1 ")
        self.assertRedirects(resp, reverse("reports:graduate"))
        self.assertEqual(self.status(self.s1), "alumni")
        self.assertTrue(AuditLog.objects.filter(action="CLASS_GRADUATED").exists())

    def test_permissions_and_scope(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("reports:graduate")).status_code, 403)
        self.assertEqual(self.post().status_code, 403)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post(cls=self.class_b.pk, confirm="B-Class").status_code, 404)
        self.assertEqual(self.client.get(reverse("reports:graduate"), {"cls": self.class_b.pk}).status_code, 404)
        self.assertEqual(self.status(self.s_b), "enrolled")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("reports:graduate")).status_code, 302)