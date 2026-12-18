import json
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.db.models import F
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.attendance.models import AttendancePunch as P
from apps.attendance.models import StudentAttendanceMark
from apps.audit.models import AuditLog
from apps.audit.services import log as audit_log
from apps.communication.models import Notification
from apps.core import erp_testkit
from apps.students import services as student_services

from . import anomalies, services
from .models import FaceTemplate
from .tests import BioBase, vec


class StudentBase(BioBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make = erp_testkit.make_student
        cls.principal = User.objects.create_user(
            "pr", "pr@example.com", erp_testkit.PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))
        cls.s1 = make(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s_b = make(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        link = student_services.add_guardian(cls.s1, name="Mr Verma", relation="father",
                                             phone="9111111111", is_primary=True)
        cls.parent, _pw = student_services.create_guardian_login(link.guardian)
        for student, seed, admin in ((cls.s1, 11, cls.admin_a), (cls.s2, 12, cls.admin_a), (cls.s_b, 13, cls.admin_b)):
            services.enroll_student(student=student, embeddings=[vec(seed)], model_name="m1", consent=True,
                                    consent_note="Form signed by parent", recorded_by=admin)

    def punch_of(self, student):
        return list(P.all_objects.filter(student=student).order_by("id"))

    def marks_of(self, student):
        return list(StudentAttendanceMark.all_objects.filter(student=student).order_by("id"))

    def age(self, student):
        P.all_objects.filter(student=student).update(punched_at=F("punched_at") - timedelta(minutes=10))


class EnrollStudentTests(StudentBase):
    def post(self, **extra):
        data = {"student_id": self.s1.pk, "model_name": "m1", "consent": True,
                "consent_note": "Form 7 signed by father", "embeddings": [vec(21)]}
        data.update(extra)
        data = {k: v for k, v in data.items() if v is not None}
        return self.client.post(reverse("biometrics:enroll_api"), data=json.dumps(data),
                                content_type="application/json")

    def test_service_stores_encrypted_template_with_note(self):
        template = FaceTemplate.all_objects.filter(student=self.s1).first()
        self.assertEqual((template.user_id, template.consent_note), (None, "Form signed by parent"))
        self.assertNotIn("0.", template.embedding_enc)
        self.assertEqual(template.school_id, self.a.pk)

    def test_service_rules(self):
        base = dict(student=self.s2, embeddings=[vec(31)], model_name="m1", consent=True,
                    consent_note="Form 9", recorded_by=self.admin_a)
        for label, override in (("no consent", dict(consent=False)), ("no note", dict(consent_note=" ")),
                                ("short note", dict(consent_note="x")), ("no model", dict(model_name="")),
                                ("too many", dict(embeddings=[vec(i) for i in range(6)])),
                                ("other model", dict(model_name="other")),
                                ("bad vector", dict(embeddings=[[1, 2, 3]]))):
            with self.subTest(case=label):
                with self.assertRaises(services.BiometricError):
                    services.enroll_student(**{**base, **override})
        from apps.students.models import Student
        Student.all_objects.filter(pk=self.s2.pk).update(status="withdrawn")
        self.s2.refresh_from_db()
        with self.assertRaises(services.BiometricError):
            services.enroll_student(**{**base, "embeddings": [vec(32)]})

    def test_template_owner_integrity(self):
        with self.assertRaises(ValueError):
            FaceTemplate.all_objects.create(school=self.a, embedding_enc="x", dimension=128, model_name="m",
                                            consent_given_at=datetime.now().astimezone())
        with self.assertRaises(ValueError):
            FaceTemplate.all_objects.create(school=self.a, student=self.s_b, embedding_enc="x", dimension=128,
                                            model_name="m", consent_given_at=datetime.now().astimezone())

    def test_api(self):
        FaceTemplate.all_objects.filter(student=self.s1).delete()
        self.client.force_login(self.admin_a)
        self.assertEqual(self.post().status_code, 201)
        self.assertTrue(AuditLog.objects.filter(action="FACE_ENROLLED", object_type="Student").exists())
        for extra in ({"student_id": self.s_b.pk}, {"student_id": "1"}, {"student_id": True},
                      {"user_id": self.teacher_a.pk}, {"student_id": None}, {"consent_note": None}):
            with self.subTest(extra=extra):
                self.assertEqual(self.post(**extra).status_code, 400)
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.post().status_code, 403)

    def test_pages_and_delete(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("biometrics:student_template_list"))
        self.assertContains(resp, "Asha")
        self.assertNotContains(resp, "Bob")
        staff_rows = self.client.get(reverse("biometrics:template_list")).context["rows"]
        self.assertTrue(all(r["user_id"] is not None for r in staff_rows))
        self.assertEqual(self.client.post(reverse("biometrics:student_template_delete", args=[self.s_b.pk])).status_code, 404)
        self.client.post(reverse("biometrics:student_template_delete", args=[self.s1.pk]))
        self.assertFalse(FaceTemplate.all_objects.filter(student=self.s1).exists())
        self.assertTrue(AuditLog.objects.filter(action="FACE_TEMPLATES_DELETED", object_type="Student").exists())
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("biometrics:student_template_list")).status_code, 403)


class StudentKioskTests(StudentBase):
    def test_student_in_out_marks_and_notifies(self):
        cfg = att.get_settings(self.a)
        cfg.late_after = time(23, 59)
        cfg.save()

        body = self.kiosk(vec(11, noise=0.01)).json()
        self.assertEqual((body["result"], body["kind"], body["name"], body["punch"]), ("ok", "student", "Asha", "IN"))
        punch = self.punch_of(self.s1)[0]
        self.assertEqual((punch.user_id, punch.method, punch.status), (None, "face", "accepted"))
        self.assertIsNotNone(punch.verification_score)
        marks = self.marks_of(self.s1)
        self.assertEqual((len(marks), marks[0].status, marks[0].marked_by_id), (1, "present", None))
        self.age(self.s1)
        self.assertEqual(self.kiosk(vec(11, noise=0.01)).json()["punch"], "OUT")
        self.assertEqual(len(self.marks_of(self.s1)), 1)
        notes = Notification.all_objects.filter(user=self.parent).order_by("id")
        self.assertEqual([n.title for n in notes], ["Asha arrived at school", "Asha left school"])
        self.assertIn("Asha Pupil", notes[0].body)

    def test_duplicate_is_rejected_without_notice(self):
        self.kiosk(vec(11, noise=0.01))
        body = self.kiosk(vec(11, noise=0.01)).json()
        self.assertEqual(body["result"], "rejected")
        self.assertEqual(Notification.all_objects.filter(user=self.parent).count(), 1)
        self.assertEqual(len(self.marks_of(self.s1)), 1)

    def test_late_arrival_and_existing_mark_kept(self):
        cfg = att.get_settings(self.a)
        cfg.late_after = time(0, 0)
        cfg.save()
        self.kiosk(vec(11, noise=0.01))
        self.assertEqual(self.marks_of(self.s1)[0].status, "late")
        StudentAttendanceMark.all_objects.create(school=self.a, student=self.s2, date=att.local_today(self.a),
                                                 status="absent", marked_by=self.teacher_a)
        self.kiosk(vec(12, noise=0.01))
        self.assertEqual([m.status for m in self.marks_of(self.s2)], ["absent"])

    def test_staff_still_work_and_other_school_never_matches(self):
        body = self.kiosk(vec(1)).json()
        self.assertEqual((body["result"], body["kind"]), ("ok", "staff"))
        self.assertEqual(P.all_objects.filter(user=self.teacher_a).count(), 1)
        self.assertEqual(self.kiosk(vec(13, noise=0.01)).json()["result"], "no_match")
        self.assertEqual(self.punch_of(self.s_b), [])

    def test_ambiguous_between_a_student_and_a_staff_face(self):
        services.enroll_student(student=self.s2, embeddings=[vec(1, noise=0.001)], model_name="m1", consent=True,
                                consent_note="Form 3", recorded_by=self.admin_a)
        self.assertEqual(self.kiosk(vec(1)).json()["result"], "no_match")
        self.assertEqual(P.all_objects.count(), 0)

    def test_withdrawn_student_stops_matching(self):
        student_services.change_status(student=self.s1, new_status="withdrawn", reason="x", user=None)
        self.assertEqual(self.kiosk(vec(11, noise=0.01)).json()["result"], "no_match")
        self.assertEqual(self.punch_of(self.s1), [])

    def test_no_guardian_login_and_notification_failure_do_not_block(self):
        self.assertEqual(self.kiosk(vec(12, noise=0.01)).json()["result"], "ok")     # Ben has no guardian login
        self.age(self.s1)
        with mock.patch.object(services, "Notification") as broken:
            broken.all_objects.create.side_effect = RuntimeError("down")
            self.assertEqual(self.kiosk(vec(11, noise=0.01)).json()["result"], "ok")
        self.assertEqual(len(self.punch_of(self.s1)), 1)


@override_settings(FACE_MATCH_THRESHOLD=0.6)
class AnomalyTests(StudentBase):
    MON = date(2026, 6, 8)           # a Monday

    def at(self, hour, minute, day=None):
        return datetime.combine(day or self.MON, time(hour, minute), tzinfo=att.school_tz(self.a))

    def punch(self, student, kind, hour, minute, *, day=None, score=0.1, status="accepted", school=None):
        return P.all_objects.create(school=school or self.a, student=student, punch_type=kind,
                                    punched_at=self.at(hour, minute, day), method="face", device_ref="kiosk:1",
                                    status=status, verification_score=score)

    def kinds(self, start=None, end=None):
        rows = anomalies.find_anomalies(self.a, start or self.MON, end or self.MON)["rows"]
        return sorted(r["kind"] for r in rows)

    def test_a_normal_day_is_clean(self):
        self.punch(self.s1, "IN", 8, 0)
        self.punch(self.s1, "OUT", 14, 0)
        self.assertEqual(self.kinds(), [])

    def test_each_finding(self):
        self.punch(self.s1, "IN", 3, 0)
        self.punch(self.s1, "OUT", 14, 0)
        self.assertEqual(self.kinds(), ["odd_hours"])
        # P.all_objects.all().delete() if False else None

    def test_non_working_day_borderline_rapid_and_no_exit(self):
        sunday = date(2026, 6, 7)
        self.punch(self.s1, "IN", 8, 0, day=sunday)
        self.punch(self.s1, "OUT", 14, 0, day=sunday)
        self.assertEqual(self.kinds(sunday, sunday), ["non_working_day"])
        self.punch(self.s2, "IN", 8, 0, score=0.55)
        self.punch(self.s2, "OUT", 14, 0, score=0.2)
        self.assertEqual(self.kinds(), ["borderline"])
        self.punch(self.s_b, "IN", 8, 0, school=self.b)       # other school: ignored
        self.assertEqual(self.kinds(), ["borderline"])

    def test_rapid_cycle_and_no_exit(self):
        self.punch(self.s1, "IN", 8, 0)
        self.punch(self.s1, "OUT", 8, 5)
        self.assertEqual(self.kinds(), ["rapid_cycle"])
        self.punch(self.s2, "IN", 8, 0)
        self.assertEqual(self.kinds(), ["no_exit", "rapid_cycle"])

    def test_conflict_with_an_absent_mark(self):
        self.punch(self.s1, "IN", 8, 0)
        self.punch(self.s1, "OUT", 14, 0)
        mark = lambda status: StudentAttendanceMark.all_objects.create(
            school=self.a, student=self.s1, date=self.MON, status=status, marked_by=self.teacher_a)
        mark("absent")
        self.assertEqual(self.kinds(), ["conflict"])
        mark("present")                                        # the latest mark wins
        self.assertEqual(self.kinds(), [])

    def test_rejected_punches_are_ignored(self):
        self.punch(self.s1, "IN", 3, 0, status="rejected")
        self.assertEqual(self.kinds(), [])

    def test_unknown_faces_threshold(self):
        today = att.local_today(self.a)
        for _ in range(4):
            audit_log("KIOSK_NO_MATCH", school=self.a, object_type="RegisteredDevice",
                      object_id=self.device.pk, message="x")
        self.assertEqual(self.kinds(today, today), [])
        audit_log("KIOSK_NO_MATCH", school=self.a, object_type="RegisteredDevice",
                  object_id=self.device.pk, message="x")
        rows = anomalies.find_anomalies(self.a, today, today)["rows"]
        self.assertEqual([(r["kind"], r["who"]) for r in rows], [("unknown_faces", "Kiosk Gate")])

    def test_view_access_range_and_filter(self):
        self.punch(self.s1, "IN", 3, 0)
        self.punch(self.s1, "OUT", 14, 0)
        url = reverse("biometrics:anomalies")
        self.client.force_login(self.principal)
        resp = self.client.get(url, {"start": "2026-06-08", "end": "2026-06-08"})
        self.assertEqual([r["kind"] for r in resp.context["rows"]], ["odd_hours"])
        self.assertContains(resp, "Asha Pupil (student)")
        resp = self.client.get(url, {"start": "2026-01-01", "end": "2026-06-08", "kind": "no_exit"})
        self.assertEqual((resp.context["end"] - resp.context["start"]).days, 30)
        self.assertEqual(resp.context["rows"], [])
        resp = self.client.get(url, {"start": "junk", "end": "junk"})
        self.assertEqual(resp.status_code, 200)
        for user in (self.teacher_a,):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)