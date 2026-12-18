import json
from datetime import date, datetime, time, timedelta
from io import StringIO

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as att
from apps.communication.models import Notification
from apps.hr.models import Holiday
from apps.students import services as student_services

from . import services
from .models import LocationPing, ReminderLog, Stop, StudentTransport, Trip
from .tests import TBase

MON = date(2026, 6, 8)   # a Monday


class PingBase(TBase):
    def setUp(self):
        self.token = services.create_driver_token(self.driver)
        self.assign(self.s1)
        self.trip = services.start_trip(self.driver, "morning")

    def post(self, pings, trip=None, token=None, raw=None):
        body = raw if raw is not None else {"pings": pings}
        return self.client.post(
            reverse("transport:api_pings", args=[(trip or self.trip).pk]), data=json.dumps(body),
            content_type="application/json", HTTP_X_DRIVER_TOKEN=token or self.token)


class PingApiTests(PingBase):
    def test_batch_validation(self):
        now = timezone.now()
        pings = [
            {"lat": 25.7, "lon": 83.1},
            {"lat": 25.71, "lon": 83.11, "at": (now - timedelta(minutes=10)).isoformat()},
            {"lat": 999, "lon": 83.1},
            {"lat": 25.7, "lon": 83.1, "at": (now + timedelta(hours=1)).isoformat()},
            {"lat": 25.7, "lon": 83.1, "at": "2026-01-01T10:00:00"},
            {"lat": True, "lon": 83.1},
            "junk",
            {"lat": 25.7, "lon": 83.1, "at": (now - timedelta(days=3)).isoformat()},
        ]
        body = self.post(pings).json()
        self.assertEqual((body["accepted"], body["rejected"], body["duplicate"]), (2, 6, 0))
        self.assertEqual(LocationPing.all_objects.count(), 2)

    def test_duplicates_are_skipped(self):
        at = (timezone.now() - timedelta(minutes=1)).isoformat()
        first = self.post([{"lat": 25.7, "lon": 83.1, "at": at}]).json()
        again = self.post([{"lat": 25.7, "lon": 83.1, "at": at}]).json()
        self.assertEqual((first["accepted"], again["accepted"], again["duplicate"]), (1, 0, 1))

    def test_after_end_only_earlier_points_accepted(self):
        services.end_trip(self.trip)
        ended = timezone.now() - timedelta(hours=2)
        Trip.all_objects.filter(pk=self.trip.pk).update(ended_at=ended)
        late = {"lat": 25.7, "lon": 83.1, "at": (timezone.now() - timedelta(minutes=10)).isoformat()}
        early = {"lat": 25.7, "lon": 83.1, "at": (ended - timedelta(minutes=1)).isoformat()}
        body = self.post([late, early]).json()
        self.assertEqual((body["accepted"], body["rejected"]), (1, 1))

    def test_other_driver_cannot_ping(self):
        token2 = services.create_driver_token(self.driver2)
        self.assertEqual(self.post([{"lat": 1, "lon": 1}], token=token2).status_code, 400)
        self.assertEqual(self.post([{"lat": 1, "lon": 1}], token="dt_bad").status_code, 401)
        self.assertEqual(LocationPing.all_objects.count(), 0)

    def test_bad_payloads(self):
        now = timezone.now()
        too_many = [{"lat": 25.7, "lon": 83.1, "at": (now - timedelta(seconds=i)).isoformat()} for i in range(101)]
        for pings in ([], too_many):
            self.assertEqual(self.post(pings).status_code, 400)
        self.assertEqual(self.post(None, raw={"pings": "x"}).status_code, 400)
        self.assertEqual(self.post(None, raw={}).status_code, 400)
        self.assertEqual(LocationPing.all_objects.count(), 0)

    def test_pings_are_immutable(self):
        services.record_pings(self.trip, [{"lat": 25.7, "lon": 83.1}])
        ping = LocationPing.all_objects.get()
        ping.latitude = 1
        with self.assertRaises(ValueError):
            ping.save()
        with self.assertRaises(ValueError):
            ping.delete()


class ParentTrackTests(PingBase):
    def parent(self, student, phone):
        link = student_services.add_guardian(student, name="P", relation="mother", phone=phone)
        user, _pw = student_services.create_guardian_login(link.guardian)
        return user

    def state(self, student):
        return self.client.get(reverse("transport:parent_track", args=[student.pk])).context["pos"]["state"]

    def test_state_flow(self):
        self.client.force_login(self.parent(self.s1, "9444444444"))
        self.assertEqual(self.state(self.s1), "waiting")
        services.record_pings(self.trip, [{"lat": 25.7, "lon": 83.1}])
        resp = self.client.get(reverse("transport:parent_track", args=[self.s1.pk]))
        self.assertEqual(resp.context["pos"]["state"], "live")
        self.assertContains(resp, "google.com/maps?q=25.700000,83.100000")
        self.assertIn("no-store", resp["Cache-Control"])
        LocationPing.all_objects.update(recorded_at=timezone.now() - timedelta(minutes=40))
        resp = self.client.get(reverse("transport:parent_track", args=[self.s1.pk]))
        self.assertEqual(resp.context["pos"]["state"], "stale")
        self.assertNotContains(resp, "google.com/maps")
        services.end_trip(self.trip)
        self.assertEqual(self.state(self.s1), "no_trip")

    def test_not_on_transport(self):
        self.client.force_login(self.parent(self.s3, "9555555555"))
        self.assertEqual(self.state(self.s3), "not_on_transport")

    def test_access_rules(self):
        self.client.force_login(self.parent(self.s1, "9444444444"))
        self.assertEqual(self.client.get(reverse("transport:parent_track", args=[self.s2.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("transport:parent_track", args=[self.s_b.pk])).status_code, 404)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("transport:parent_track", args=[self.s1.pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("transport:parent_track", args=[self.s1.pk])).status_code, 302)


class ReminderTests(TBase):
    def setUp(self):
        Stop.all_objects.filter(pk=self.stop1.pk).update(planned_time=time(8, 0))
        self.assign(self.s1)

    def at(self, hour, minute, day=MON):
        return datetime.combine(day, time(hour, minute), tzinfo=att.school_tz(self.a))

    def run_at(self, hour, minute, day=MON):
        return services.run_reminders(self.a, now=self.at(hour, minute, day))

    def count(self, user):
        return Notification.all_objects.filter(user=user).count()

    def test_levels_progress_once_each(self):
        self.assertEqual(self.run_at(8, 5), 0)
        self.assertEqual(self.run_at(8, 12), 1)
        self.assertEqual((self.count(self.driver), self.count(self.manager)), (1, 0))
        self.assertEqual(self.run_at(8, 13), 0)
        self.assertEqual(self.run_at(8, 22), 1)
        self.assertEqual((self.count(self.driver), self.count(self.manager)), (1, 1))
        self.assertEqual(self.run_at(8, 35), 1)
        self.assertEqual(self.count(self.admin_a), 1)
        self.assertEqual(self.count(self.teacher_a), 0)

    def test_late_first_run_sends_only_the_highest_level(self):
        self.assertEqual(self.run_at(8, 35), 1)
        self.assertEqual((self.count(self.driver), self.count(self.manager), self.count(self.admin_a)), (0, 0, 1))
        self.assertEqual(set(ReminderLog.all_objects.values_list("level", flat=True)), {1, 2, 3})
        self.assertEqual(self.run_at(8, 40), 0)

    def test_skips(self):
        self.assertEqual(self.run_at(8, 30, day=date(2026, 6, 7)), 0)          # Sunday
        Holiday.all_objects.create(school=self.a, date=MON, name="H")
        self.assertEqual(self.run_at(8, 30), 0)
        Holiday.all_objects.all().delete()
        self.assertEqual(self.run_at(11, 30), 0)                                # more than 3 hours late
        Stop.all_objects.filter(pk=self.stop1.pk).update(planned_time=None)
        self.assertEqual(self.run_at(8, 30), 0)
        Stop.all_objects.filter(pk=self.stop1.pk).update(planned_time=time(8, 0))
        StudentTransport.all_objects.all().delete()
        self.assertEqual(self.run_at(8, 30), 0)                                 # no students
        self.assign(self.s1)
        Trip.all_objects.create(school=self.a, route=self.route, driver=self.driver, kind="morning", date=MON)
        self.assertEqual(self.run_at(8, 30), 0)                                 # trip already started
        self.assertEqual(ReminderLog.all_objects.count(), 0)

    def test_command_and_purge(self):
        out = StringIO()
        call_command("run_transport_reminders", stdout=out)
        self.assertIn("reminder(s) sent", out.getvalue())
        trip = services.start_trip(self.driver, "morning")
        now = timezone.now()
        LocationPing.all_objects.create(school=self.a, trip=trip, latitude=1, longitude=1,
                                        recorded_at=now - timedelta(days=40))
        LocationPing.all_objects.create(school=self.a, trip=trip, latitude=1, longitude=1, recorded_at=now)
        self.assertEqual(services.purge_old_pings(30), 1)
        self.assertEqual(LocationPing.all_objects.count(), 1)