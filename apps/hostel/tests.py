from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.fees import services as fee_services
from apps.fees.models import Concession, FeeHead, Invoice
from apps.students import services as student_services
from apps.students.models import Student
from apps.tenants.models import AcademicSession

from . import services
from .models import Allocation, Hostel, Room

D = Decimal
PW = erp_testkit.PW
make_student = erp_testkit.make_student


class HBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = lambda school, code: Role.all_objects.get(school=school, code=code)
        cls.warden = User.objects.create_user("ward", "w@example.com", PW, school=cls.a, role=role(cls.a, "warden"))
        cls.principal = User.objects.create_user("pr", "pr@example.com", PW, school=cls.a, role=role(cls.a, "principal"))
        cls.accountant = User.objects.create_user("acc", "acc@example.com", PW, school=cls.a, role=role(cls.a, "accountant"))
        cls.boys = Hostel.all_objects.create(school=cls.a, name="Boys Block", kind="boys")
        cls.girls = Hostel.all_objects.create(school=cls.a, name="Girls Block", kind="girls")
        cls.mixed = Hostel.all_objects.create(school=cls.a, name="Mixed Block", kind="mixed")
        cls.hostel_b = Hostel.all_objects.create(school=cls.b, name="B Hostel", kind="mixed")
        cls.r_boys = Room.all_objects.create(school=cls.a, hostel=cls.boys, number="101", capacity=2)
        cls.r_girls = Room.all_objects.create(school=cls.a, hostel=cls.girls, number="201", capacity=2)
        cls.r_mix = Room.all_objects.create(school=cls.a, hostel=cls.mixed, number="301", capacity=1)
        cls.r_b = Room.all_objects.create(school=cls.b, hostel=cls.hostel_b, number="1", capacity=2)
        cls.s1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s3 = make_student(cls.a, cls.class1, cls.sec1, first="Cara", roll=3)
        cls.girl = make_student(cls.a, cls.class1, cls.sec1, first="Gita", roll=4)
        Student.all_objects.filter(pk=cls.girl.pk).update(gender="F")
        cls.s_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def alloc(self, student, room=None):
        return services.allocate_student(
            school=self.a, admission_no=student.admission_no, room=room or self.r_boys, by=self.warden)

    def today(self):
        return fee_services.local_today(self.a)


class AllocationServiceTests(HBase):
    def test_allocate_and_vacate(self):
        a = self.alloc(self.s1)
        self.assertEqual((a.start_date, a.end_date, a.allocated_by_id), (self.today(), None, self.warden.pk))
        done = services.vacate(a, reason="  Left  ")
        self.assertEqual((done.end_date, done.vacate_reason), (self.today(), "Left"))
        with self.assertRaises(services.HostelError):
            services.vacate(a)
        self.alloc(self.s2)
        self.alloc(self.s3)   # the bed freed by vacating is usable again

    def test_gender_rules(self):
        with self.assertRaises(services.HostelError):
            self.alloc(self.girl, self.r_boys)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s1, self.r_girls)
        self.alloc(self.girl, self.r_girls)
        self.alloc(self.s1, self.r_mix)
        Student.all_objects.filter(pk=self.s2.pk).update(gender="O")
        with self.assertRaises(services.HostelError):
            self.alloc(self.s2, self.r_boys)
        self.assertTrue(services.gender_ok("mixed", "O"))

    def test_capacity_and_single_room(self):
        self.alloc(self.s1)
        self.alloc(self.s2)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s3)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s1, self.r_mix)    # already has a room
        self.assertEqual(Allocation.all_objects.count(), 2)

    def test_rejections(self):
        Student.all_objects.filter(pk=self.s_b.pk).update(admission_no="BOB-ONLY")
        for admission in ("NOPE", "BOB-ONLY", " "):
            with self.assertRaises(services.HostelError):
                services.allocate_student(school=self.a, admission_no=admission, room=self.r_boys, by=None)
        with self.assertRaises(services.HostelError):
            services.allocate_student(school=self.a, admission_no=self.s1.admission_no, room=self.r_b, by=None)
        student_services.change_status(student=self.s2, new_status="withdrawn", reason="x", user=None)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s2)
        Room.all_objects.filter(pk=self.r_boys.pk).update(is_active=False)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s1)
        Room.all_objects.filter(pk=self.r_boys.pk).update(is_active=True)
        Hostel.all_objects.filter(pk=self.boys.pk).update(is_active=False)
        with self.assertRaises(services.HostelError):
            self.alloc(self.s1)

    def test_model_integrity(self):
        a = self.alloc(self.s1)
        with self.assertRaises(ValueError):
            a.delete()
        with self.assertRaises(ValueError):
            Allocation.all_objects.create(school=self.a, student=self.s2, room=self.r_boys,
                                          start_date=self.today(), end_date=self.today() - timedelta(days=1))
        with self.assertRaises(ValueError):
            Allocation.all_objects.create(school=self.a, student=self.s_b, room=self.r_boys,
                                          start_date=self.today())


class HostelFeeTests(HBase):
    def setUp(self):
        self.head = FeeHead.all_objects.create(school=self.a, name="Hostel")
        self.head_b = FeeHead.all_objects.create(school=self.b, name="Hostel")
        self.due = self.today() + timedelta(days=30)

    def gen(self, **extra):
        kwargs = dict(school=self.a, fee_head=self.head, amount=D("1000"), title="Hostel T1", due_date=self.due)
        kwargs.update(extra)
        return services.generate_hostel_invoices(**kwargs)

    def test_invoices_for_current_residents_only(self):
        self.alloc(self.s1)
        past = self.alloc(self.s2)
        services.vacate(past)
        self.alloc(self.s3, self.r_mix)
        self.assertEqual(self.gen(), (2, 0))
        self.assertEqual(set(Invoice.all_objects.filter(school=self.a).values_list("student_id", flat=True)),
                         {self.s1.pk, self.s3.pk})
        inv = Invoice.all_objects.get(student=self.s1)
        self.assertEqual((inv.total_amount, inv.status, inv.lines.count()), (D("1000.00"), "unpaid", 1))

    def test_rerun_skips_and_withdrawn_excluded(self):
        self.alloc(self.s1)
        self.alloc(self.s2)
        self.assertEqual(self.gen(), (2, 0))
        self.assertEqual(self.gen(), (0, 2))
        self.assertEqual(self.gen(title="Hostel T2"), (2, 0))
        student_services.change_status(student=self.s2, new_status="withdrawn", reason="x", user=None)
        self.assertEqual(self.gen(title="Hostel T3"), (1, 0))

    def test_concession_applies(self):
        self.alloc(self.s1)
        Concession.all_objects.create(school=self.a, student=self.s1, session=self.session_a,
                                      fee_head=self.head, kind="percent", value=D("50"), reason="x")
        self.gen()
        self.assertEqual(Invoice.all_objects.get(student=self.s1).total_amount, D("500.00"))

    def test_validation(self):
        self.alloc(self.s1)
        for extra in ({"title": " "}, {"amount": D("0")}, {"due_date": self.today() - timedelta(days=1)},
                      {"fee_head": self.head_b}):
            with self.subTest(extra=list(extra)):
                with self.assertRaises(services.HostelError):
                    self.gen(**extra)
        AcademicSession.all_objects.filter(school=self.a).update(is_current=False)
        with self.assertRaises(services.HostelError):
            self.gen()
        self.assertEqual(Invoice.all_objects.count(), 0)

    def test_view_needs_both_permissions(self):
        self.alloc(self.s1)
        data = {"fee_head": self.head.pk, "amount": "800", "title": "Hostel V", "due_date": self.due.isoformat()}
        for user in (self.warden, self.accountant, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("hostel:hostel_fees")).status_code, 403)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("hostel:hostel_fees")).status_code, 200)
        self.assertEqual(self.client.post(reverse("hostel:hostel_fees"), data).status_code, 302)
        self.assertEqual(Invoice.all_objects.get(title="Hostel V").total_amount, D("800.00"))
        self.assertTrue(AuditLog.objects.filter(action="HOSTEL_FEES_GENERATED").exists())
        bad = dict(data, fee_head=self.head_b.pk, title="Other")
        self.assertEqual(self.client.post(reverse("hostel:hostel_fees"), bad).status_code, 200)


class ManagementViewTests(HBase):
    def test_hostel_create_edit_and_rules(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("hostel:hostel_create"),
                                {"name": "New Block", "kind": "mixed", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Hostel.all_objects.filter(school=self.a, name="New Block").exists())
        self.assertEqual(self.client.post(reverse("hostel:hostel_create"),
                                          {"name": "boys block", "kind": "boys", "is_active": "on"}).status_code, 200)
        other_warden = User.objects.create_user(
            "wb", "wb@example.com", PW, school=self.b, role=Role.all_objects.get(school=self.b, code="warden"))
        self.assertEqual(self.client.post(reverse("hostel:hostel_create"), {
            "name": "X", "kind": "mixed", "warden": other_warden.pk, "is_active": "on"}).status_code, 200)
        self.assertFalse(Hostel.all_objects.filter(name="X").exists())
        resp = self.client.post(reverse("hostel:hostel_edit", args=[self.mixed.pk]), {
            "name": "Mixed Block", "kind": "mixed", "warden": self.warden.pk, "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.mixed.refresh_from_db()
        self.assertEqual(self.mixed.warden_id, self.warden.pk)

    def test_hostel_edit_guards(self):
        self.alloc(self.s1)
        self.client.force_login(self.admin_a)
        url = reverse("hostel:hostel_edit", args=[self.boys.pk])
        self.assertEqual(self.client.post(url, {"name": "Boys Block", "kind": "boys"}).status_code, 200)       # deactivate
        self.assertEqual(self.client.post(url, {"name": "Boys Block", "kind": "girls", "is_active": "on"}).status_code, 200)
        self.boys.refresh_from_db()
        self.assertEqual((self.boys.is_active, self.boys.kind), (True, "boys"))

    def test_room_create_edit_and_guards(self):
        self.client.force_login(self.admin_a)
        url = reverse("hostel:room_create", args=[self.boys.pk])
        self.assertEqual(self.client.post(url, {"number": "102", "capacity": "3", "is_active": "on"}).status_code, 302)
        for data in ({"number": "102", "capacity": "3"}, {"number": "103", "capacity": "0"}, {"number": "104", "capacity": "99"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(Room.all_objects.filter(hostel=self.boys).count(), 2)
        self.alloc(self.s1)
        self.alloc(self.s2)
        edit = reverse("hostel:room_edit", args=[self.r_boys.pk])
        self.assertEqual(self.client.post(edit, {"number": "101", "capacity": "1", "is_active": "on"}).status_code, 200)
        self.assertEqual(self.client.post(edit, {"number": "101", "capacity": "2"}).status_code, 200)
        self.assertEqual(self.client.post(edit, {"number": "101", "capacity": "4", "is_active": "on"}).status_code, 302)
        self.r_boys.refresh_from_db()
        self.assertEqual(self.r_boys.capacity, 4)

    def test_other_school_objects_are_hidden(self):
        self.client.force_login(self.admin_a)
        for name, arg in (("hostel_detail", self.hostel_b.pk), ("hostel_edit", self.hostel_b.pk),
                          ("room_edit", self.r_b.pk), ("room_create", self.hostel_b.pk)):
            self.assertEqual(self.client.get(reverse(f"hostel:{name}", args=[arg])).status_code, 404)
        alloc_b = Allocation.all_objects.create(school=self.b, student=self.s_b, room=self.r_b, start_date=self.today())
        self.assertEqual(self.client.post(reverse("hostel:vacate", args=[alloc_b.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("hostel:hostels")), "B Hostel")


class AllocationViewTests(HBase):
    def test_warden_allocates_and_vacates(self):
        self.client.force_login(self.warden)
        resp = self.client.post(reverse("hostel:allocate"), {"admission_no": self.s1.admission_no, "room": self.r_boys.pk})
        self.assertEqual(resp.status_code, 302)
        alloc = Allocation.all_objects.get()
        self.assertTrue(AuditLog.objects.filter(action="HOSTEL_ALLOCATED").exists())
        again = self.client.post(reverse("hostel:allocate"), {"admission_no": self.s1.admission_no, "room": self.r_boys.pk})
        self.assertEqual(again.status_code, 200)
        self.client.post(reverse("hostel:vacate", args=[alloc.pk]), {"reason": "Term over"})
        alloc.refresh_from_db()
        self.assertEqual((alloc.end_date, alloc.vacate_reason), (self.today(), "Term over"))
        self.assertTrue(AuditLog.objects.filter(action="HOSTEL_VACATED").exists())

    def test_other_school_room_not_selectable(self):
        self.client.force_login(self.warden)
        resp = self.client.post(reverse("hostel:allocate"), {"admission_no": self.s1.admission_no, "room": self.r_b.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Allocation.all_objects.count(), 0)

    def test_list_filters_and_scope(self):
        a1 = self.alloc(self.s1)
        self.alloc(self.s2)
        services.vacate(a1)
        self.client.force_login(self.warden)
        names = lambda **p: {a.student.first_name for a in self.client.get(reverse("hostel:allocations"), p).context["page"]}
        self.assertEqual(names(), {"Ben"})
        self.assertEqual(names(status="past"), {"Asha"})
        self.assertEqual(names(status="all"), {"Asha", "Ben"})
        self.assertEqual(names(status="all", q="asha"), {"Asha"})

    def test_access_matrix(self):
        rows = [(self.teacher_a, 403, 403, 403), (self.principal, 200, 403, 403),
                (self.warden, 200, 200, 403), (self.admin_a, 200, 200, 200)]
        for user, view, allocate, manage in rows:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("hostel:hostels")).status_code, view)
                self.assertEqual(self.client.get(reverse("hostel:allocations")).status_code, view)
                self.assertEqual(self.client.get(reverse("hostel:allocate")).status_code, allocate)
                self.assertEqual(self.client.get(reverse("hostel:hostel_create")).status_code, manage)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("hostel:hostels")).status_code, 302)

    def test_hostel_pages_show_counts(self):
        self.alloc(self.s1)
        self.client.force_login(self.warden)
        rows = {r["hostel"].name: r for r in self.client.get(reverse("hostel:hostels")).context["rows"]}
        self.assertEqual((rows["Boys Block"]["beds"], rows["Boys Block"]["used"]), (2, 1))
        detail = self.client.get(reverse("hostel:hostel_detail", args=[self.boys.pk]))
        room = detail.context["rooms"][0]
        self.assertEqual((room["used"], room["free"]), (1, 1))


class DashboardTests(HBase):
    def test_stats_and_cards(self):
        self.alloc(self.s1)
        self.assertEqual(services.dashboard_stats(self.a), {"residents": 1, "beds": 5, "free": 4})
        self.assertEqual(services.dashboard_stats(self.b), {"residents": 0, "beds": 2, "free": 2})
        Room.all_objects.filter(pk=self.r_mix.pk).update(is_active=False)
        self.assertEqual(services.dashboard_stats(self.a)["beds"], 4)
        self.client.force_login(self.principal)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertEqual(dict(resp.context["cards"])["Hostel residents"], 1)
        self.assertIn("Hostel beds", [w["title"] for w in resp.context["charts"]])
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertNotIn("Hostel residents", dict(resp.context["cards"]))