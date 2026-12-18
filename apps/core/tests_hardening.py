from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.core import erp_testkit, prodcheck
from apps.core.ratelimit import client_ip
from apps.transport import services as transport_services
from apps.transport.tests import TBase

LIMITS = [
    {"name": "t-otp", "urls": ["accounts:otp_request"], "methods": ["POST"], "mode": "all", "limit": 2, "window": 60},
    {"name": "t-login", "urls": ["accounts:login"], "methods": ["POST"], "mode": "no_redirect", "limit": 2, "window": 60},
    {"name": "t-card", "urls": ["idcards:verify"], "methods": ["GET"], "mode": "all", "limit": 3, "window": 60},
    {"name": "t-api", "urls": ["transport:api_*"], "methods": ["GET", "POST"], "mode": "failures",
     "limit": 3, "window": 60},
]


class ClientIpTests(SimpleTestCase):
    def request(self, forwarded=None):
        extra = {"REMOTE_ADDR": "9.9.9.9"}
        if forwarded:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return RequestFactory().get("/", **extra)

    @override_settings(TRUSTED_PROXY_COUNT=0)
    def test_forwarded_header_ignored_without_trusted_proxy(self):
        self.assertEqual(client_ip(self.request("1.1.1.1")), "9.9.9.9")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_one_proxy_takes_the_last_entry(self):
        self.assertEqual(client_ip(self.request("6.6.6.6, 1.2.3.4")), "1.2.3.4")

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_two_proxies_and_short_header(self):
        self.assertEqual(client_ip(self.request("6.6.6.6, 1.2.3.4, 5.5.5.5")), "1.2.3.4")
        self.assertEqual(client_ip(self.request("1.2.3.4")), "9.9.9.9")


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS=LIMITS)
class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_all_mode_blocks_after_the_limit_and_only_for_that_method(self):
        url = reverse("accounts:otp_request")
        codes = [self.client.post(url, {}).status_code for _ in range(3)]
        self.assertNotIn(429, codes[:2])
        self.assertEqual(codes[2], 429)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_failed_logins_count_and_block(self):
        url = reverse("accounts:login")
        codes = [self.client.post(url, {}).status_code for _ in range(3)]
        self.assertEqual(codes[2], 429)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_public_card_verification_is_limited_with_retry_after(self):
        url = reverse("idcards:verify", args=["x" * 43])
        codes = [self.client.get(url).status_code for _ in range(4)]
        self.assertEqual(codes, [404, 404, 404, 429])
        self.assertEqual(self.client.get(url).get("Retry-After"), "60")

    def test_api_failures_block_with_json_and_other_addresses_are_unaffected(self):
        url = reverse("transport:api_route")
        for _ in range(3):
            self.assertEqual(self.client.get(url, HTTP_X_DRIVER_TOKEN="dt_bad").status_code, 401)
        blocked = self.client.get(url, HTTP_X_DRIVER_TOKEN="dt_bad")
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()["result"], "error")
        other = self.client.get(url, HTTP_X_DRIVER_TOKEN="dt_bad", REMOTE_ADDR="10.9.9.9")
        self.assertEqual(other.status_code, 401)

    def test_addresses_are_counted_separately(self):
        url = reverse("accounts:otp_request")
        for _ in range(3):
            self.client.post(url, {}, REMOTE_ADDR="10.0.0.1")
        self.assertEqual(self.client.post(url, {}, REMOTE_ADDR="10.0.0.1").status_code, 429)
        self.assertNotEqual(self.client.post(url, {}, REMOTE_ADDR="10.0.0.2").status_code, 429)

    @override_settings(RATE_LIMIT_ENABLED=False)
    def test_can_be_switched_off(self):
        url = reverse("accounts:otp_request")
        self.assertNotIn(429, [self.client.post(url, {}).status_code for _ in range(10)])


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS=LIMITS)
class ValidTokensAreNotCountedTests(TBase):
    def test_successful_api_calls_never_trip_the_failure_limit(self):
        cache.clear()
        self.addCleanup(cache.clear)
        token = transport_services.create_driver_token(self.driver)
        url = reverse("transport:api_route")
        codes = {self.client.get(url, HTTP_X_DRIVER_TOKEN=token).status_code for _ in range(6)}
        self.assertNotIn(429, codes)
        self.assertNotIn(401, codes)


class SecurityHeaderTests(erp_testkit.BaseERPTest):
    def test_headers_and_no_store_for_signed_in_pages(self):
        resp = self.client.get(reverse("accounts:login"))
        self.assertIn("geolocation=(self)", resp["Permissions-Policy"])
        self.assertEqual(resp["Cross-Origin-Opener-Policy"], "same-origin")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("dashboard:home"))
        self.assertIn("no-store", resp["Cache-Control"])

    def test_json_responses_keep_their_own_caching(self):
        resp = self.client.get(reverse("transport:api_route"), HTTP_X_DRIVER_TOKEN="dt_bad")
        self.assertNotIn("no-store", resp.get("Cache-Control", ""))


class HealthTests(TestCase):
    def test_ok_failure_and_methods(self):
        resp = self.client.get(reverse("healthz"))
        self.assertEqual((resp.status_code, resp.json()), (200, {"status": "ok"}))
        self.assertEqual(self.client.post(reverse("healthz")).status_code, 405)
        with mock.patch("apps.core.health.connection") as broken:
            broken.cursor.side_effect = RuntimeError("down")
            resp = self.client.get(reverse("healthz"))
        self.assertEqual((resp.status_code, resp.json()), (503, {"status": "error"}))


GOOD = dict(
    DEBUG=False, SECRET_KEY="k" * 50, ALLOWED_HOSTS=["erp.example.com"], FIELD_ENCRYPTION_KEY="f" * 40,
    BIOMETRIC_KEY="b" * 40, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SECURE_SSL_REDIRECT=True,
    SECURE_HSTS_SECONDS=31536000, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
    RATE_LIMIT_ENABLED=True, PUBLIC_BASE_URL="https://erp.example.com",
)


class ProductionCheckTests(SimpleTestCase):
    def levels(self, **overrides):
        with override_settings(**{**GOOD, **overrides}):
            return {i: level for i, level, _t in prodcheck.run_checks(include_django=False)}

    def test_good_configuration_has_no_failures(self):
        levels = self.levels()
        self.assertNotIn(prodcheck.FAIL, levels.values())
        for check_id in ("debug", "secret_key", "hosts", "field_key", "biometric_key", "https",
                         "hsts", "email", "rate_limit", "public_url"):
            self.assertEqual(levels[check_id], prodcheck.OK, check_id)

    def test_each_serious_problem_fails(self):
        cases = {
            "debug": dict(DEBUG=True),
            "secret_key": dict(SECRET_KEY=prodcheck.DEV_KEY),
            "hosts": dict(ALLOWED_HOSTS=["*"]),
            "field_key": dict(FIELD_ENCRYPTION_KEY=""),
            "https": dict(SESSION_COOKIE_SECURE=False),
            "email": dict(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend"),
            "rate_limit": dict(RATE_LIMIT_ENABLED=False),
        }
        for check_id, override in cases.items():
            with self.subTest(check=check_id):
                self.assertEqual(self.levels(**override)[check_id], prodcheck.FAIL)

    def test_softer_problems_warn(self):
        self.assertEqual(self.levels(SECURE_HSTS_SECONDS=0)["hsts"], prodcheck.WARN)
        self.assertEqual(self.levels(PUBLIC_BASE_URL="http://x.test")["public_url"], prodcheck.WARN)
        self.assertEqual(self.levels(BIOMETRIC_KEY="")["biometric_key"], prodcheck.WARN)
        self.assertEqual(self.levels(SECURE_SSL_REDIRECT=False)["ssl_redirect"], prodcheck.WARN)
        self.assertEqual(self.levels()["database"], prodcheck.WARN)      # tests run on SQLite

    def test_django_deployment_checks_are_included(self):
        with override_settings(**GOOD):
            ids = [i for i, _l, _t in prodcheck.run_checks(include_django=True)]
        self.assertIn("debug", ids)