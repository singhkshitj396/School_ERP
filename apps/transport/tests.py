import json
from datetime import timedelta

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit

from . import services
from .models import BoardingMark, DriverToken, Route, SosAlert, Stop, StudentTransport, Trip, Vehicle

PW = erp_testkit.PW
make_student = erp_testkit.make_student


class TBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = lambda school, code: Role.all_objects.get(school=school, code=code)
        cls.manager = User.objects.create_user("tm", "tm@example.com", PW, school=cls.a, role=role(cls.a, "transport_manager"))
        cls.principal = User.objects.create_user("pr", "pr@example.com", PW, school=cls.a, role=role(cls.a, "principal"))
        cls.driver = User.objects.create_user("drv", "d@example.com", PW, school=cls.a, role=role(cls.a, "driver"))
        cls.driver2 = User.objects.create_user("drv2", "d2@example.com", PW, school=cls.a, role=role(cls.a, "driver"))
        cls.driver_b = User.objects.create_user("drvb", "db@example.com", PW, school=cls.b, role=role(cls.b, "driver"))
        cls.vehicle = Vehicle.all_objects.create(school=cls.a, reg_no="UP65AB1234", capacity=2)
        cls.route = Route.all_objects.create(school=cls.a, name="North", vehicle=cls.vehicle, driver=cls.driver)
        cls.stop1 = Stop.all_objects.create(school=cls.a, route=cls.route, name="Gate", order=1)
        cls.stop2 = Stop.all_objects.create(school=cls.a, route=cls.route, name="Market", order=2)
        cls.s1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s3 = make_student(cls.a, cls.class1, cls.sec1, first="Cara", roll=3)
        cls.s_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def assign(self, student, stop=None):
        return services.assign_student(school=self.a, admission_no=student.admission_no, stop=stop or self.stop1)


class AssignTests(TBase):
    def test_assign_move_and_capacity(self):
        self.assign(self.s1)
        self.assign(self.s2, self.stop2)
        with self.assertRaises(services.TransportError):
            self.assign(self.s3)
        self.assign(self.s1, self.stop2)   # moving does not count twice
        self.assertEqual(StudentTransport.all_objects.get(student=self.s1).stop_id, self.stop2.pk)

    def test_rejections(self):
        from apps.students.models import Student
        Student.all_objects.filter(pk=self.s_b.pk).update(admission_no="BOB-ONLY")
        for admission in ("NOPE", "BOB-ONLY"):
            with self.assertRaises(services.TransportError):
                services.assign_student(school=self.a, admission_no=admission, stop=self.stop1)
        novehicle = Route.all_objects.create(school=self.a, name="Empty")
        stop = Stop.all_objects.create(school=self.a, route=novehicle, name="S", order=1)
        with self.assertRaises(services.TransportError):
            self.assign(self.s1, stop)

    def test_view_and_permissions(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("transport:assign"), {"admission_no": self.s1.admission_no, "stop": self.stop1.pk})
        self.assertEqual(StudentTransport.all_objects.count(), 1)
        self.client.force_login(self.principal)
        self.assertEqual(self.client.post(reverse("transport:assign"), {}).status_code, 403)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("transport:routes")).status_code, 403)


class ManagementTests(TBase):
    def test_vehicle_and_route_crud_scoped(self):
        self.client.force_login(self.manager)
        resp = self.client.post(reverse("transport:vehicle_create"), {"reg_no": " up65cd9999 ", "capacity": "40", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Vehicle.all_objects.filter(school=self.a, reg_no="UP65CD9999").exists())
        dup = self.client.post(reverse("transport:vehicle_create"), {"reg_no": "up65ab1234", "capacity": "5"})
        self.assertEqual(dup.status_code, 200)
        resp = self.client.post(reverse("transport:route_create"), {"name": "South", "driver": self.driver_b.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Route.all_objects.filter(name="South").exists())

    def test_stop_order_unique_and_delete_protection(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("transport:stop_add", args=[self.route.pk]), {"name": "X", "order": "1"})
        self.assertEqual(Stop.all_objects.filter(route=self.route).count(), 2)
        self.assign(self.s1)
        self.client.post(reverse("transport:stop_delete", args=[self.stop1.pk]))
        self.assertTrue(Stop.all_objects.filter(pk=self.stop1.pk).exists())

    def test_other_school_route_404(self):
        other = Route.all_objects.create(school=self.b, name="B route")
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("transport:route_detail", args=[other.pk])).status_code, 404)


class DocumentTests(TBase):
    def test_expiring_documents_and_dashboard(self):
        today = services.local_today(self.a)
        Vehicle.all_objects.filter(pk=self.vehicle.pk).update(
            insurance_expiry=today - timedelta(days=2), puc_expiry=today + timedelta(days=10),
            fitness_expiry=today + timedelta(days=90))
        docs = services.expiring_documents(self.a)
        self.assertEqual([(d["document"], d["expired"]) for d in docs], [("Insurance", True), ("PUC", False)])
        self.client.force_login(self.principal)
        cards = dict(self.client.get(reverse("dashboard:home")).context["cards"])
        self.assertEqual(cards["Vehicle documents due"], 2)
        self.assertContains(self.client.get(reverse("transport:alerts")), "Insurance")


class TokenTests(TBase):
    def test_token_hashed_shown_once_and_rules(self):
        self.client.force_login(self.manager)
        resp = self.client.post(reverse("transport:driver_token", args=[self.route.pk]))
        token = resp.context["token"]
        self.assertTrue(token.startswith("dt_"))
        self.assertNotEqual(DriverToken.all_objects.get().token_hash, token)
        self.assertEqual(services.authenticate_driver(token), self.driver)
        self.assertIsNone(services.authenticate_driver("dt_wrong"))
        DriverToken.all_objects.update(is_active=False)
        self.assertIsNone(services.authenticate_driver(token))
        with self.assertRaises(services.TransportError):
            services.create_driver_token(self.teacher_a)


class ApiTests(TBase):
    def setUp(self):
        self.token = services.create_driver_token(self.driver)
        self.assign(self.s1)
        self.assign(self.s2, self.stop2)

    def call(self, name, args=None, data=None, token=None, method="post"):
        url = reverse(f"transport:{name}", args=args or [])
        headers = {"HTTP_X_DRIVER_TOKEN": self.token if token is None else token}
        if method == "get":
            return self.client.get(url, **headers)
        return self.client.post(url, data=json.dumps(data or {}), content_type="application/json", **headers)

    def start(self, kind="morning"):
        return self.call("api_trip_start", data={"kind": kind}).json()["trip_id"]

    def test_auth_required(self):
        for token in ("", "dt_bad"):
            self.assertEqual(self.call("api_route", token=token, method="get").status_code, 401)
        self.assertEqual(self.call("api_sos", data={}, token="").status_code, 401)

    def test_route_and_trip_start_rules(self):
        body = self.call("api_route", method="get").json()
        self.assertEqual((body["route"], body["vehicle"], len(body["stops"])), ("North", "UP65AB1234", 2))
        self.assertEqual(self.call("api_trip_start", data={"kind": "morning"}).status_code, 201)
        self.assertEqual(self.call("api_trip_start", data={"kind": "morning"}).status_code, 400)
        self.assertEqual(self.call("api_trip_start", data={"kind": "night"}).status_code, 400)
        self.assertEqual(self.call("api_trip_start", data={"kind": "afternoon"}).status_code, 201)
        self.assertTrue(AuditLog.objects.filter(action="TRIP_STARTED").exists())

    def test_driver_without_route_cannot_start(self):
        token = services.create_driver_token(self.driver2)
        self.assertEqual(self.call("api_trip_start", data={"kind": "morning"}, token=token).status_code, 400)
        self.assertEqual(self.call("api_route", token=token, method="get").status_code, 404)

    def test_boarding_flow_latest_wins_and_append_only(self):
        trip = self.start()
        listing = self.call("api_boarding", [trip], method="get").json()["students"]
        self.assertEqual([(s["name"], s["boarded"]) for s in listing], [("Asha Pupil", None), ("Ben Pupil", None)])
        r = self.call("api_boarding_mark", [trip], {"marks": [{"student_id": self.s1.pk, "boarded": True}]})
        self.assertEqual(r.json()["changed"], 1)
        self.call("api_boarding_mark", [trip], {"marks": [{"student_id": self.s1.pk, "boarded": True}]})
        self.call("api_boarding_mark", [trip], {"marks": [{"student_id": self.s1.pk, "boarded": False}]})
        self.assertEqual(BoardingMark.all_objects.count(), 2)
        self.assertIs(services.current_marks(Trip.all_objects.get(pk=trip))[self.s1.pk], False)
        mark = BoardingMark.all_objects.first()
        with self.assertRaises(ValueError):
            mark.delete()

    def test_invalid_marks_rejected(self):
        trip = self.start()
        bad = [
            {"marks": []}, {"marks": "x"}, {"marks": [{"student_id": "1", "boarded": True}]},
            {"marks": [{"student_id": self.s3.pk, "boarded": True}]},    # not on route
            {"marks": [{"student_id": self.s_b.pk, "boarded": True}]},   # other school
            {"marks": [{"student_id": self.s1.pk, "boarded": "yes"}]},
        ]
        for data in bad:
            with self.subTest(data=str(data)[:40]):
                self.assertEqual(self.call("api_boarding_mark", [trip], data).status_code, 400)
        self.assertEqual(BoardingMark.all_objects.count(), 0)

    def test_trip_belongs_to_its_driver_and_end(self):
        trip = self.start()
        token2 = services.create_driver_token(self.driver2)
        self.assertEqual(self.call("api_boarding", [trip], token=token2, method="get").status_code, 400)
        self.assertEqual(self.call("api_trip_end", [trip]).status_code, 200)
        self.assertEqual(self.call("api_trip_end", [trip]).status_code, 400)
        r = self.call("api_boarding_mark", [trip], {"marks": [{"student_id": self.s1.pk, "boarded": True}]})
        self.assertEqual(r.status_code, 400)

    def test_bad_json_and_methods(self):
        url = reverse("transport:api_trip_start")
        r = self.client.post(url, data="nope", content_type="application/json", HTTP_X_DRIVER_TOKEN=self.token)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(url, HTTP_X_DRIVER_TOKEN=self.token).status_code, 405)

    def test_sos_and_staff_views(self):
        trip = self.start()
        r = self.call("api_sos", data={"trip_id": trip, "lat": 25.7, "lon": 83.1, "note": "x" * 500})
        self.assertEqual(r.status_code, 201)
        alert = SosAlert.all_objects.get()
        self.assertEqual((alert.latitude, len(alert.note), alert.trip_id), (25.7, 200, trip))
        self.call("api_sos", data={"lat": 999, "lon": "abc"})
        self.assertIsNone(SosAlert.all_objects.order_by("-id").first().latitude)
        self.client.force_login(self.manager)
        self.client.post(reverse("transport:sos_resolve", args=[alert.pk]))
        alert.refresh_from_db()
        self.assertIsNotNone(alert.resolved_at)
        self.assertContains(self.client.get(reverse("transport:trips")), "North")
        resp = self.client.get(reverse("transport:trips"))
        row = resp.context["rows"][0]
        self.assertEqual((row["total"], row["unmarked"]), (2, 2))

    def test_csrf_not_required_for_api(self):
        from django.test import Client
        strict = Client(enforce_csrf_checks=True)
        r = strict.get(reverse("transport:api_route"), HTTP_X_DRIVER_TOKEN=self.token)
        self.assertEqual(r.status_code, 200)