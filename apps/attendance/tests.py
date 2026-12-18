from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.academics.models import Subject, SubjectAssignment
from apps.core import erp_testkit

from . import services
from .models import (
    AttendancePunch, AttendanceSettings, CampusZone, StudentAttendanceMark,
)

P = AttendancePunch
PW = erp_testkit.PW
INSIDE = {"lat": "25.7601", "lon": "83.1501", "accuracy": "20"}
OUTSIDE = {"lat": "26.5", "lon": "84.0", "accuracy": "20"}


class AttBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        CampusZone.all_objects.create(
            school=cls.a, name="Main", latitude=25.76, longitude=83.15, radius_m=200)

    def punch(self, data):
        return self.client.post(reverse("attendance:my_punch"), data)

    def set_mode(self, mode):
        cfg = services.get_settings(self.a)
        cfg.geofence_mode = mode
        cfg.save()

    def age(self, user, minutes=10):
        for p in P.all_objects.filter(user=user):
            P.all_objects.filter(pk=p.pk).update(punched_at=p.punched_at - timedelta(minutes=minutes))


class SelfPunchTests(AttBase):
    def test_inside_zone_accepted_then_out(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.punch(INSIDE).status_code, 302)
        first = P.all_objects.get(user=self.teacher_a)
        self.assertEqual((first.punch_type, first.status, first.method), ("IN", "accepted", "mobile"))
        self.age(self.teacher_a)
        self.punch(INSIDE)
        self.assertEqual(P.all_objects.filter(user=self.teacher_a, punch_type="OUT").count(), 1)

    def test_outside_flagged_in_flag_mode(self):
        self.client.force_login(self.teacher_a)
        self.punch(OUTSIDE)
        p = P.all_objects.get(user=self.teacher_a)
        self.assertEqual(p.status, "flagged")
        self.assertIn("Outside", p.flag_reason)

    def test_outside_rejected_in_reject_mode(self):
        self.set_mode("reject")
        self.client.force_login(self.teacher_a)
        self.punch(OUTSIDE)
        p = P.all_objects.get(user=self.teacher_a)
        self.assertEqual(p.status, "rejected")
        self.assertEqual(services.next_punch_type(self.a, self.teacher_a), "IN")

    def test_geofence_off_accepts_anything(self):
        self.set_mode("off")
        self.client.force_login(self.teacher_a)
        self.punch(OUTSIDE)
        self.assertEqual(P.all_objects.get(user=self.teacher_a).status, "accepted")

    def test_missing_location_rejected(self):
        self.set_mode("reject")
        self.client.force_login(self.teacher_a)
        self.punch({})
        self.assertEqual(P.all_objects.get(user=self.teacher_a).status, "rejected")

    def test_low_accuracy_rejected(self):
        self.set_mode("reject")
        self.client.force_login(self.teacher_a)
        self.punch(dict(INSIDE, accuracy="900"))
        p = P.all_objects.get(user=self.teacher_a)
        self.assertEqual(p.status, "rejected")
        self.assertIn("accuracy", p.flag_reason)

    def test_invalid_coordinates_treated_as_missing(self):
        self.set_mode("reject")
        self.client.force_login(self.teacher_a)
        self.punch({"lat": "999", "lon": "abc", "accuracy": "10"})
        self.assertEqual(P.all_objects.get(user=self.teacher_a).status, "rejected")

    def test_duplicate_rejected(self):
        self.client.force_login(self.teacher_a)
        self.punch(INSIDE)
        self.punch(INSIDE)
        statuses = list(P.all_objects.filter(user=self.teacher_a).order_by("id").values_list("status", flat=True))
        self.assertEqual(statuses, ["accepted", "rejected"])

    def test_impossible_speed_flagged(self):
        CampusZone.all_objects.create(
            school=self.a, name="Far", latitude=26.2, longitude=83.15, radius_m=500)
        self.client.force_login(self.teacher_a)
        self.punch(INSIDE)
        self.age(self.teacher_a, minutes=10)
        self.punch({"lat": "26.2", "lon": "83.15", "accuracy": "10"})
        last = P.all_objects.filter(user=self.teacher_a).order_by("-id").first()
        self.assertEqual(last.status, "flagged")
        self.assertIn("speed", last.flag_reason)

    def test_superuser_without_school_cannot_punch(self):
        root = User.objects.create_superuser("root", "r@example.com", PW)
        self.client.force_login(root)
        resp = self.punch(INSIDE)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(P.all_objects.count(), 0)

    def test_parent_role_forbidden(self):
        from apps.accounts.models import Role
        role = Role.all_objects.get(school=self.a, code="parent")
        parent = User.objects.create_user("par", password=PW, school=self.a, role=role)
        self.client.force_login(parent)
        self.assertEqual(self.punch(INSIDE).status_code, 403)

    def test_anonymous_redirected(self):
        self.assertEqual(self.punch(INSIDE).status_code, 302)
        self.assertEqual(P.all_objects.count(), 0)


class PunchImmutabilityTests(AttBase):
    def make(self):
        return P.all_objects.create(
            school=self.a, user=self.teacher_a, punch_type="IN",
            punched_at=timezone.now(), method="manual")

    def test_cannot_edit_or_delete(self):
        p = self.make()
        p.punch_type = "OUT"
        with self.assertRaises(ValueError):
            p.save()
        with self.assertRaises(ValueError):
            p.delete()

    def test_exactly_one_person_required(self):
        with self.assertRaises(ValueError):
            P.all_objects.create(school=self.a, punch_type="IN",
                                 punched_at=timezone.now(), method="manual")


class ManualPunchTests(AttBase):
    def data(self, **extra):
        local = timezone.now().astimezone(services.school_tz(self.a)) - timedelta(hours=1)
        d = {"user": self.teacher_a.pk, "punch_type": "IN",
             "date": local.date().isoformat(), "time": local.strftime("%H:%M"),
             "reason": "Device was offline"}
        d.update(extra)
        return d

    def test_admin_manual_punch(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("attendance:manual_punch"), self.data())
        self.assertEqual(resp.status_code, 302)
        p = P.all_objects.get(user=self.teacher_a)
        self.assertEqual((p.method, p.recorded_by_id), ("manual", self.admin_a.pk))

    def test_reason_required(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("attendance:manual_punch"), self.data(reason=""))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(P.all_objects.count(), 0)

    def test_future_rejected(self):
        tomorrow = (timezone.now() + timedelta(days=2)).date().isoformat()
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("attendance:manual_punch"), self.data(date=tomorrow))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(P.all_objects.count(), 0)

    def test_teacher_forbidden(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("attendance:manual_punch")).status_code, 403)

    def test_other_school_user_not_selectable(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("attendance:manual_punch"), self.data(user=self.admin_b.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(P.all_objects.count(), 0)


class SummaryTests(AttBase):
    def at(self, hour, minute=0):
        tz = services.school_tz(self.a)
        return datetime(2026, 6, 10, hour, minute, tzinfo=tz)

    def punches(self, *items):
        return [P(punch_type=t, punched_at=when, status="accepted") for t, when in items]

    def run_summary(self, *items):
        cfg = services.get_settings(self.a)
        return services.summarize(self.punches(*items), cfg, services.school_tz(self.a))

    def test_absent(self):
        self.assertEqual(self.run_summary()["status"], "absent")

    def test_present_on_time(self):
        r = self.run_summary(("IN", self.at(9, 0)), ("OUT", self.at(16, 0)))
        self.assertEqual((r["status"], r["late"], r["hours"]), ("present", False, 7.0))

    def test_late(self):
        r = self.run_summary(("IN", self.at(9, 30)), ("OUT", self.at(16, 0)))
        self.assertTrue(r["late"])

    def test_half_day(self):
        r = self.run_summary(("IN", self.at(9, 0)), ("OUT", self.at(11, 0)))
        self.assertEqual(r["status"], "half_day")

    def test_incomplete_without_out(self):
        self.assertEqual(self.run_summary(("IN", self.at(9, 0)))["status"], "incomplete")

    def test_only_out_is_incomplete(self):
        self.assertEqual(self.run_summary(("OUT", self.at(16, 0)))["status"], "incomplete")

    def test_rejected_punches_excluded_from_report(self):
        self.set_mode("reject")
        self.client.force_login(self.teacher_a)
        self.punch(OUTSIDE)  # rejected
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("attendance:staff_day"))
        row = [r for r in resp.context["rows"] if r["user"].pk == self.teacher_a.pk][0]
        self.assertEqual(row["status"], "absent")

    def test_staff_day_requires_permission(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("attendance:staff_day")).status_code, 403)


class ZoneAndLogTests(AttBase):
    def test_zone_create_and_delete(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("attendance:zone_create"), {
            "name": "Gate 2", "latitude": "25.7", "longitude": "83.1", "radius_m": "100", "is_active": "on"})
        zone = CampusZone.all_objects.get(school=self.a, name="Gate 2")
        self.client.post(reverse("attendance:zone_delete", args=[zone.pk]))
        self.assertFalse(CampusZone.all_objects.filter(pk=zone.pk).exists())

    def test_invalid_zone_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("attendance:zone_create"), {
            "name": "Bad", "latitude": "200", "longitude": "83.1", "radius_m": "100"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(CampusZone.all_objects.filter(name="Bad").exists())

    def test_cannot_delete_other_school_zone(self):
        z = CampusZone.all_objects.create(school=self.b, name="B", latitude=1, longitude=1, radius_m=100)
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.post(reverse("attendance:zone_delete", args=[z.pk])).status_code, 404)

    def test_settings_edit(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("attendance:settings"), {
            "geofence_mode": "reject", "max_accuracy_m": "50", "duplicate_window_seconds": "60",
            "late_after": "09:30", "half_day_hours": "4"})
        cfg = AttendanceSettings.objects.get(school=self.a)
        self.assertEqual((cfg.geofence_mode, cfg.max_accuracy_m), ("reject", 50))

    def test_teacher_cannot_open_zones(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("attendance:zone_list")).status_code, 403)

    def test_punch_log_scoped(self):
        P.all_objects.create(school=self.a, user=self.teacher_a, punch_type="IN",
                             punched_at=timezone.now(), method="manual", reason="marker-a")
        P.all_objects.create(school=self.b, user=self.admin_b, punch_type="IN",
                             punched_at=timezone.now(), method="manual", reason="marker-b")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("attendance:punch_log"))
        self.assertContains(resp, "marker-a")
        self.assertNotContains(resp, "marker-b")


class StudentMarkTests(AttBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.stu = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Mina", roll=1)
        cls.stu_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def today(self):
        return services.local_today(self.a)

    def mark(self, status, day=None, section=None):
        section = section or self.sec1
        return self.client.post(
            reverse("attendance:student_mark", args=[section.pk]),
            {"date": (day or self.today()).isoformat(), f"status_{self.stu.pk}": status})

    def give_teacher_section(self):
        subject = Subject.all_objects.create(school=self.a, name="Maths", code="MATH")
        SubjectAssignment.all_objects.create(
            school=self.a, section=self.sec1, subject=subject, teacher=self.teacher_a)

    def test_admin_marks_and_correction_appends(self):
        self.client.force_login(self.admin_a)
        self.mark("absent")
        self.mark("present")
        rows = StudentAttendanceMark.all_objects.filter(student=self.stu).order_by("id")
        self.assertEqual([r.status for r in rows], ["absent", "present"])
        current = services.current_marks(self.a, [self.stu.pk], self.today())
        self.assertEqual(current[self.stu.pk].status, "present")

    def test_same_status_adds_no_row(self):
        self.client.force_login(self.admin_a)
        self.mark("present")
        self.mark("present")
        self.assertEqual(StudentAttendanceMark.all_objects.filter(student=self.stu).count(), 1)

    def test_future_date_rejected(self):
        self.client.force_login(self.admin_a)
        self.mark("present", day=self.today() + timedelta(days=1))
        self.assertEqual(StudentAttendanceMark.all_objects.count(), 0)

    def test_invalid_status_rejected(self):
        self.client.force_login(self.admin_a)
        self.mark("hacked")
        self.assertEqual(StudentAttendanceMark.all_objects.count(), 0)

    def test_marks_are_immutable(self):
        self.client.force_login(self.admin_a)
        self.mark("present")
        m = StudentAttendanceMark.all_objects.get(student=self.stu)
        m.status = "absent"
        with self.assertRaises(ValueError):
            m.save()
        with self.assertRaises(ValueError):
            m.delete()

    def test_teacher_without_assignment_gets_404(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.get(reverse("attendance:student_mark", args=[self.sec1.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_teacher_with_assignment_can_mark(self):
        self.give_teacher_section()
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.mark("late").status_code, 302)
        self.assertEqual(StudentAttendanceMark.all_objects.get(student=self.stu).status, "late")

    def test_other_school_section_404(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("attendance:student_mark", args=[self.sec_b.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_student_not_in_section_rejected_by_service(self):
        with self.assertRaises(services.AttendanceError):
            services.save_student_marks(
                self.sec1, self.today(), {self.stu_b.pk: "present"}, self.admin_a)

    def test_withdrawn_student_not_listed(self):
        from apps.students import services as student_services
        student_services.change_status(
            student=self.stu, new_status="withdrawn", reason="Left", user=None)
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("attendance:student_mark", args=[self.sec1.pk]))
        self.assertEqual(resp.context["rows"], [])