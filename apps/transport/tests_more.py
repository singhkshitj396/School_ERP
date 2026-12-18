from django.urls import reverse

from apps.attendance.models import StudentAttendanceMark
from apps.audit.models import AuditLog
from apps.students import services as student_services

from . import services
from .models import DriverToken, Route, Stop
from .tests import TBase


class StopOrderTests(TBase):
    def post(self, stop, direction):
        return self.client.post(reverse("transport:stop_move", args=[stop.pk]), {"direction": direction})

    def test_swap_and_edges(self):
        self.client.force_login(self.manager)
        self.post(self.stop2, "up")
        self.stop1.refresh_from_db(); self.stop2.refresh_from_db()
        self.assertEqual((self.stop2.order, self.stop1.order), (1, 2))
        self.post(self.stop2, "up")                       # already first: nothing changes
        self.stop2.refresh_from_db()
        self.assertEqual(self.stop2.order, 1)
        self.post(self.stop1, "down")                     # already last
        self.stop1.refresh_from_db()
        self.assertEqual(self.stop1.order, 2)
        self.post(self.stop1, "sideways")
        self.stop1.refresh_from_db()
        self.assertEqual(self.stop1.order, 2)

    def test_permissions_and_scope(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.post(self.stop1, "down").status_code, 403)
        other = Stop.all_objects.create(school=self.b, route=Route.all_objects.create(school=self.b, name="B"), name="X", order=1)
        self.client.force_login(self.manager)
        self.assertEqual(self.post(other, "down").status_code, 404)


class DropStopTests(TBase):
    def test_morning_uses_pickup_and_afternoon_uses_drop(self):
        services.assign_student(school=self.a, admission_no=self.s1.admission_no,
                                stop=self.stop1, drop_stop=self.stop2)
        morning = services.start_trip(self.driver, "morning")
        afternoon = services.start_trip(self.driver, "afternoon")
        self.assertEqual(services.boarding_list(morning)[0]["stop"], "Gate")
        self.assertEqual(services.boarding_list(afternoon)[0]["stop"], "Market")

    def test_same_stop_means_no_drop_and_other_route_rejected(self):
        link = services.assign_student(school=self.a, admission_no=self.s1.admission_no,
                                       stop=self.stop1, drop_stop=self.stop1)
        self.assertIsNone(link.drop_stop_id)
        other = Route.all_objects.create(school=self.a, name="East")
        far = Stop.all_objects.create(school=self.a, route=other, name="Far", order=1)
        with self.assertRaises(services.TransportError):
            services.assign_student(school=self.a, admission_no=self.s1.admission_no,
                                    stop=self.stop1, drop_stop=far)

    def test_view_assigns_drop_and_reassign_clears_it(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("transport:assign"), {
            "admission_no": self.s1.admission_no, "stop": self.stop1.pk, "drop_stop": self.stop2.pk})
        self.assertEqual(self.s1.transport.drop_stop_id, self.stop2.pk)
        self.client.post(reverse("transport:assign"), {
            "admission_no": self.s1.admission_no, "stop": self.stop1.pk, "drop_stop": ""})
        self.s1.refresh_from_db()
        self.assertIsNone(self.s1.transport.drop_stop_id)

    def test_stop_with_drop_students_cannot_be_deleted(self):
        services.assign_student(school=self.a, admission_no=self.s1.admission_no,
                                stop=self.stop1, drop_stop=self.stop2)
        self.client.force_login(self.manager)
        self.client.post(reverse("transport:stop_delete", args=[self.stop2.pk]))
        self.assertTrue(Stop.all_objects.filter(pk=self.stop2.pk).exists())


class TokenRevokeTests(TBase):
    def test_revoke_stops_the_token_and_is_scoped(self):
        token = services.create_driver_token(self.driver)
        row = DriverToken.all_objects.get(user=self.driver)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("transport:route_detail", args=[self.route.pk]))
        self.assertEqual(len(page.context["tokens"]), 1)
        self.client.post(reverse("transport:token_revoke", args=[row.pk]))
        self.assertIsNone(services.authenticate_driver(token))
        self.assertTrue(AuditLog.objects.filter(action="DRIVER_TOKEN_REVOKED").exists())
        services.create_driver_token(self.driver_b)
        row_b = DriverToken.all_objects.get(user=self.driver_b)
        self.assertEqual(self.client.post(reverse("transport:token_revoke", args=[row_b.pk])).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.post(reverse("transport:token_revoke", args=[row.pk])).status_code, 403)

    def test_route_pages_work_without_driver_or_vehicle(self):
        bare = Route.all_objects.create(school=self.a, name="Bare")
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("transport:routes")).status_code, 200)
        self.assertEqual(self.client.get(reverse("transport:route_detail", args=[bare.pk])).status_code, 200)


class AttendanceBridgeTests(TBase):
    def setUp(self):
        self.assign(self.s1)
        self.assign(self.s2, self.stop2)
        self.trip = services.start_trip(self.driver, "morning")

    def apply(self, trip=None):
        return self.client.post(reverse("transport:trip_apply_attendance", args=[(trip or self.trip).pk]))

    def marks(self, student):
        return list(StudentAttendanceMark.all_objects.filter(student=student))

    def test_boarded_students_become_present_only(self):
        services.mark_boarding(self.trip, [(self.s1.pk, True), (self.s2.pk, False)])
        self.client.force_login(self.admin_a)
        self.assertEqual(self.apply().status_code, 302)
        marks = self.marks(self.s1)
        self.assertEqual((len(marks), marks[0].status, marks[0].marked_by_id, marks[0].date),
                         (1, "present", self.admin_a.pk, self.trip.date))
        self.assertEqual(self.marks(self.s2), [])           # not boarded: never marked absent
        self.apply()
        self.assertEqual(len(self.marks(self.s1)), 1)       # idempotent
        self.assertTrue(AuditLog.objects.filter(action="BOARDING_TO_ATTENDANCE").exists())

    def test_existing_mark_is_never_overwritten(self):
        StudentAttendanceMark.all_objects.create(
            school=self.a, student=self.s1, date=self.trip.date, status="absent", marked_by=self.teacher_a)
        services.mark_boarding(self.trip, [(self.s1.pk, True)])
        self.client.force_login(self.admin_a)
        self.apply()
        marks = self.marks(self.s1)
        self.assertEqual([m.status for m in marks], ["absent"])

    def test_not_enrolled_skipped_and_afternoon_refused(self):
        services.mark_boarding(self.trip, [(self.s1.pk, True)])
        student_services.change_status(student=self.s1, new_status="withdrawn", reason="x", user=None)
        self.assertEqual(services.boarding_to_attendance(self.trip),
                         {"created": 0, "existing": 0, "not_enrolled": 1})
        afternoon = services.start_trip(self.driver, "afternoon")
        with self.assertRaises(services.TransportError):
            services.boarding_to_attendance(afternoon)

    def test_needs_both_permissions(self):
        services.mark_boarding(self.trip, [(self.s1.pk, True)])
        for user in (self.manager, self.teacher_a, self.principal):
            self.client.force_login(user)
            self.assertEqual(self.apply().status_code, 403)
        self.assertEqual(self.marks(self.s1), [])
        self.client.force_login(self.admin_b)
        self.assertEqual(self.apply().status_code, 404)