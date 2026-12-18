from django.urls import reverse

from . import services
from .models import BoardingMark, LocationPing, SosAlert, Trip
from .tests import TBase


class DriveTests(TBase):
    def setUp(self):
        self.assign(self.s1)
        self.assign(self.s2, self.stop2)
        self.client.force_login(self.driver)

    def start(self):
        self.client.post(reverse("transport:drive_start"), {"kind": "morning"})
        return Trip.all_objects.get()

    def test_page_and_start(self):
        resp = self.client.get(reverse("transport:drive"))
        self.assertEqual((resp.status_code, resp.context["route"]), (200, self.route))
        trip = self.start()
        self.assertEqual((trip.driver_id, trip.kind), (self.driver.pk, "morning"))
        self.client.post(reverse("transport:drive_start"), {"kind": "morning"})
        self.assertEqual(Trip.all_objects.count(), 1)
        resp = self.client.get(reverse("transport:drive"))
        self.assertEqual(resp.context["active"], trip)
        self.assertEqual(len(resp.context["board"]), 2)

    def test_boarding_ping_sos_and_end(self):
        trip = self.start()
        url = lambda name: reverse(f"transport:{name}", args=[trip.pk])
        self.client.post(url("drive_board"), {"student_id": self.s1.pk, "boarded": "1"})
        self.assertIs(services.current_marks(trip)[self.s1.pk], True)
        self.client.post(url("drive_board"), {"student_id": self.s3.pk, "boarded": "1"})   # not on route
        self.assertEqual(BoardingMark.all_objects.count(), 1)
        self.assertEqual(self.client.post(url("drive_ping"), {"lat": "25.7", "lon": "83.1"}).json()["accepted"], 1)
        self.assertEqual(self.client.post(url("drive_ping"), {"lat": "abc", "lon": "1"}).json()["rejected"], 1)
        self.assertEqual(LocationPing.all_objects.count(), 1)
        self.client.post(reverse("transport:drive_sos"), {
            "trip_id": trip.pk, "lat": "25.7", "lon": "83.1", "note": "Flat tyre"})
        alert = SosAlert.all_objects.get()
        self.assertEqual((alert.driver_id, alert.trip_id, alert.note), (self.driver.pk, trip.pk, "Flat tyre"))
        self.client.post(url("drive_end"))
        trip.refresh_from_db()
        self.assertIsNotNone(trip.ended_at)
        self.client.post(url("drive_board"), {"student_id": self.s1.pk, "boarded": "0"})
        self.assertEqual(BoardingMark.all_objects.count(), 1)

    def test_other_driver_and_permissions(self):
        trip = self.start()
        self.client.force_login(self.driver2)
        self.assertEqual(self.client.get(reverse("transport:drive")).context["route"], None)
        data = {"student_id": self.s1.pk, "boarded": "1", "lat": "1", "lon": "1"}
        self.client.post(reverse("transport:drive_board", args=[trip.pk]), data)
        self.client.post(reverse("transport:drive_end", args=[trip.pk]))
        self.assertEqual(self.client.post(reverse("transport:drive_ping", args=[trip.pk]), data).status_code, 400)
        trip.refresh_from_db()
        self.assertEqual((BoardingMark.all_objects.count(), trip.ended_at, LocationPing.all_objects.count()),
                         (0, None, 0))
        for user in (self.teacher_a, self.manager):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("transport:drive")).status_code, 403)
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("transport:drive_start")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("transport:drive")).status_code, 302)