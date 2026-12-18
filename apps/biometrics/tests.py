import json
import random
from datetime import timedelta

from cryptography.fernet import InvalidToken
from django.db.models import F
from django.test import Client, SimpleTestCase
from django.urls import reverse

from apps.attendance.models import AttendancePunch
from apps.audit.models import AuditLog
from apps.core import erp_testkit

from . import crypto, matching, services
from .models import FaceTemplate, RegisteredDevice

P = AttendancePunch


def vec(seed, noise=0.0, dim=128):
    base = [random.Random(seed).uniform(-0.2, 0.2) for _ in range(1)]
    r = random.Random(seed)
    base = [r.uniform(-0.2, 0.2) for _ in range(dim)]
    if noise:
        n = random.Random(seed * 1000 + 7)
        base = [x + n.uniform(-noise, noise) for x in base]
    return base


class MatchingTests(SimpleTestCase):
    def test_validate_rejects_bad_input(self):
        good = vec(1)
        bad_cases = [None, "x", [1] * 10, [1] * 5000, good[:-1] + ["a"],
                     good[:-1] + [float("nan")], good[:-1] + [float("inf")],
                     good[:-1] + [True], good[:-1] + [1e9]]
        for case in bad_cases:
            with self.subTest(case=str(case)[:30]):
                with self.assertRaises(ValueError):
                    matching.validate_vector(case)

    def test_validate_accepts_good(self):
        self.assertEqual(len(matching.validate_vector(vec(1))), 128)

    def test_identify_match(self):
        pid, d, reason = matching.identify(
            vec(1, 0.02), [(1, vec(1)), (2, vec(2))], 0.6, 0.05)
        self.assertEqual((pid, reason), (1, ""))
        self.assertLess(d, 0.6)

    def test_identify_no_match(self):
        pid, _d, reason = matching.identify(vec(9), [(1, vec(1)), (2, vec(2))], 0.6, 0.05)
        self.assertEqual((pid, reason), (None, "no_match"))

    def test_identify_ambiguous(self):
        cands = [(1, vec(1)), (2, vec(1, 0.001))]
        pid, _d, reason = matching.identify(vec(1, 0.02), cands, 0.6, 0.05)
        self.assertEqual((pid, reason), (None, "ambiguous"))

    def test_same_person_multiple_templates_not_ambiguous(self):
        cands = [(1, vec(1)), (1, vec(1, 0.001)), (2, vec(2))]
        pid, _d, _r = matching.identify(vec(1, 0.02), cands, 0.6, 0.05)
        self.assertEqual(pid, 1)

    def test_no_templates_and_dimension_mismatch(self):
        self.assertEqual(matching.identify(vec(1), [], 0.6, 0.05)[2], "no_templates")
        self.assertEqual(matching.identify(vec(1), [(1, vec(1, dim=64))], 0.6, 0.05)[2], "no_templates")

    def test_threshold_boundary(self):
        a, b = [0.0] * 64, [0.0] * 63 + [0.5]
        self.assertEqual(matching.identify(a, [(1, b)], 0.5, 0.0)[0], 1)
        self.assertIsNone(matching.identify(a, [(1, b)], 0.49, 0.0)[0])


class CryptoTests(SimpleTestCase):
    def test_roundtrip_and_not_plaintext(self):
        v = vec(3)
        token = crypto.encrypt_vector(v)
        self.assertEqual(crypto.decrypt_vector(token), v)
        self.assertNotIn(str(v[0])[:8], token)

    def test_tampering_detected(self):
        token = crypto.encrypt_vector(vec(3))
        flipped = token[:-3] + ("AAA" if token[-3:] != "AAA" else "BBB")
        with self.assertRaises((InvalidToken, ValueError)):
            crypto.decrypt_vector(flipped)


class BioBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        services.enroll(user=cls.teacher_a, embeddings=[vec(1)], model_name="m1",
                        consent=True, recorded_by=cls.admin_a)
        services.enroll(user=cls.admin_a, embeddings=[vec(2)], model_name="m1",
                        consent=True, recorded_by=cls.admin_a)
        services.enroll(user=cls.admin_b, embeddings=[vec(3)], model_name="m1",
                        consent=True, recorded_by=cls.admin_b)
        cls.device, cls.token = services.register_device(cls.a, "Gate", cls.admin_a)

    def kiosk(self, probe, token=None, client=None):
        return (client or self.client).post(
            reverse("biometrics:kiosk_punch"), data=json.dumps({"embedding": probe}),
            content_type="application/json", HTTP_X_DEVICE_TOKEN=self.token if token is None else token)

    def age(self, user):
        P.all_objects.filter(user=user).update(punched_at=F("punched_at") - timedelta(minutes=10))


class DeviceTests(BioBase):
    def test_token_hashed_and_authenticates(self):
        self.assertNotEqual(self.device.token_hash, self.token)
        self.assertEqual(services.authenticate_device(self.token).pk, self.device.pk)
        self.assertIsNone(services.authenticate_device("kd_wrong"))
        self.assertIsNone(services.authenticate_device(""))

    def test_inactive_device_rejected(self):
        RegisteredDevice.all_objects.filter(pk=self.device.pk).update(is_active=False)
        self.assertIsNone(services.authenticate_device(self.token))

    def test_register_view_shows_token_once(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("biometrics:device_create"), {"name": "Back gate"})
        self.assertEqual(resp.status_code, 200)
        token = resp.context["token"]
        self.assertContains(resp, token)
        self.assertTrue(token.startswith("kd_"))
        self.assertNotContains(self.client.get(reverse("biometrics:device_list")), token)
        self.assertTrue(AuditLog.objects.filter(action="KIOSK_REGISTERED").exists())

    def test_toggle(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("biometrics:device_toggle", args=[self.device.pk]))
        self.device.refresh_from_db()
        self.assertFalse(self.device.is_active)

    def test_teacher_forbidden(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("biometrics:device_list")).status_code, 403)
        resp = self.client.post(reverse("biometrics:device_create"), {"name": "x"})
        self.assertEqual(resp.status_code, 403)

    def test_cannot_toggle_other_school_device(self):
        other, _t = services.register_device(self.b, "B gate", self.admin_b)
        self.client.force_login(self.admin_a)
        self.assertEqual(
            self.client.post(reverse("biometrics:device_toggle", args=[other.pk])).status_code, 404)


class EnrollTests(BioBase):
    def post(self, **extra):
        data = {"user_id": self.teacher_a.pk, "model_name": "m2", "consent": True,
                "embeddings": [vec(7)]}
        data.update(extra)
        return self.client.post(reverse("biometrics:enroll_api"), data=json.dumps(data),
                                content_type="application/json")

    def setUp(self):
        FaceTemplate.all_objects.filter(user=self.teacher_a).delete()
        self.client.force_login(self.admin_a)

    def test_enroll_stores_encrypted_template(self):
        resp = self.post()
        self.assertEqual(resp.status_code, 201)
        t = FaceTemplate.all_objects.get(user=self.teacher_a)
        self.assertEqual((t.dimension, t.model_name), (128, "m2"))
        self.assertEqual(crypto.decrypt_vector(t.embedding_enc), vec(7))
        self.assertTrue(AuditLog.objects.filter(action="FACE_ENROLLED").exists())

    def test_consent_required(self):
        for value in (False, None, "yes", 1):
            with self.subTest(value=value):
                self.assertEqual(self.post(consent=value).status_code, 400)
        self.assertEqual(FaceTemplate.all_objects.filter(user=self.teacher_a).count(), 0)

    def test_other_school_user_rejected(self):
        self.assertEqual(self.post(user_id=self.admin_b.pk).status_code, 400)

    def test_bad_user_id_and_vectors(self):
        self.assertEqual(self.post(user_id="1").status_code, 400)
        self.assertEqual(self.post(user_id=True).status_code, 400)
        self.assertEqual(self.post(embeddings=[[1, 2, 3]]).status_code, 400)
        self.assertEqual(self.post(embeddings=[]).status_code, 400)
        self.assertEqual(self.post(embeddings=[vec(1)] * 6).status_code, 400)
        self.assertEqual(self.post(embeddings=[vec(1), vec(1, dim=64)]).status_code, 400)

    def test_model_mismatch_with_existing_rejected(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post(model_name="other").status_code, 400)

    def test_total_limit(self):
        self.assertEqual(self.post(embeddings=[vec(1)] * 4).status_code, 201)
        self.assertEqual(self.post(embeddings=[vec(1)] * 2).status_code, 400)

    def test_invalid_body(self):
        resp = self.client.post(reverse("biometrics:enroll_api"), data="nope",
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400)

    def test_teacher_forbidden(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.post().status_code, 403)

    def test_parent_account_cannot_be_enrolled(self):
        from apps.accounts.models import Role, User
        role = Role.all_objects.get(school=self.a, code="parent")
        parent = User.objects.create_user("par", password="Pass@12345", school=self.a, role=role)
        self.assertEqual(self.post(user_id=parent.pk).status_code, 400)

    def test_delete_templates(self):
        self.post()
        self.client.post(reverse("biometrics:template_delete", args=[self.teacher_a.pk]))
        self.assertEqual(FaceTemplate.all_objects.filter(user=self.teacher_a).count(), 0)
        self.assertTrue(AuditLog.objects.filter(action="FACE_TEMPLATES_DELETED").exists())

    def test_cannot_delete_other_school_templates(self):
        resp = self.client.post(reverse("biometrics:template_delete", args=[self.admin_b.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(FaceTemplate.all_objects.filter(user=self.admin_b).count(), 1)

    def test_list_shows_no_vectors_and_is_scoped(self):
        resp = self.client.get(reverse("biometrics:template_list"))
        self.assertContains(resp, "admin_a")
        self.assertNotContains(resp, "admin_b")


class KioskTests(BioBase):
    def test_match_creates_face_punch(self):
        resp = self.kiosk(vec(1, 0.02))
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual((body["result"], body["punch"], body["status"]), ("ok", "IN", "accepted"))
        p = P.all_objects.get(user=self.teacher_a)
        self.assertEqual((p.method, p.device_ref, p.status), ("face", f"kiosk:{self.device.pk}", "accepted"))
        self.assertLess(p.verification_score, 0.6)

    def test_duplicate_rejected_then_out_after_window(self):
        self.kiosk(vec(1, 0.02))
        self.assertEqual(self.kiosk(vec(1, 0.02)).json()["result"], "rejected")
        self.age(self.teacher_a)
        body = self.kiosk(vec(1, 0.02)).json()
        self.assertEqual((body["result"], body["punch"]), ("ok", "OUT"))

    def test_unknown_face_no_punch_and_audited(self):
        self.assertEqual(self.kiosk(vec(99)).json()["result"], "no_match")
        self.assertEqual(P.all_objects.count(), 0)
        self.assertTrue(AuditLog.objects.filter(action="KIOSK_NO_MATCH").exists())

    def test_other_school_template_never_matches(self):
        self.assertEqual(self.kiosk(vec(3, 0.02)).json()["result"], "no_match")
        self.assertEqual(P.all_objects.count(), 0)

    def test_inactive_user_template_ignored(self):
        from apps.accounts.models import User
        User.objects.filter(pk=self.teacher_a.pk).update(is_active=False)
        self.assertEqual(self.kiosk(vec(1, 0.02)).json()["result"], "no_match")

    def test_deleted_templates_stop_matching(self):
        services.delete_templates(self.teacher_a)
        self.assertEqual(self.kiosk(vec(1, 0.02)).json()["result"], "no_match")

    def test_token_errors(self):
        self.assertEqual(self.kiosk(vec(1), token="").status_code, 401)
        self.assertEqual(self.kiosk(vec(1), token="kd_wrong").status_code, 401)
        RegisteredDevice.all_objects.filter(pk=self.device.pk).update(is_active=False)
        self.assertEqual(self.kiosk(vec(1)).status_code, 401)
        self.assertEqual(P.all_objects.count(), 0)

    def test_bad_payloads(self):
        url = reverse("biometrics:kiosk_punch")
        for body in ("nope", "[]", json.dumps({"embedding": [1, 2]}), json.dumps({})):
            with self.subTest(body=body[:20]):
                resp = self.client.post(url, data=body, content_type="application/json",
                                        HTTP_X_DEVICE_TOKEN=self.token)
                self.assertEqual(resp.status_code, 400)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("biometrics:kiosk_punch")).status_code, 405)

    def test_works_without_csrf_token(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self.kiosk(vec(1, 0.02), client=strict).status_code, 200)

    def test_kiosk_punch_appears_in_staff_report(self):
        self.kiosk(vec(1, 0.02))
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("attendance:punch_log"))
        self.assertContains(resp, "Face")