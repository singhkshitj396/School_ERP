import hashlib
import hmac
import json
import os
import urllib.error
from decimal import Decimal
from unittest import mock

from django.test import Client, SimpleTestCase
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.students import services as student_services
from integrations import razorpay_gateway as gw
from integrations.base import NotConfigured

from . import online, services
from .models import Invoice, Payment, PaymentOrder
from .tests import FeeBase

D = Decimal
KEYS = {
    "RAZORPAY_KEY_ID": "rzp_test_abc",
    "RAZORPAY_KEY_SECRET": "secret123",
    "RAZORPAY_WEBHOOK_SECRET": "whsecret",
}


def env(**override):
    values = dict(KEYS)
    values.update(override)
    return mock.patch.dict(os.environ, values)


def hmac_hex(key, message):
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


class FakeResponse:
    def __init__(self, body=b'{"id": "order_1"}'):
        self._body = body

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GatewayTests(SimpleTestCase):
    def test_not_configured(self):
        with env(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            self.assertFalse(gw.is_configured())
            self.assertEqual(gw.mode(), "")
            with self.assertRaises(NotConfigured):
                gw.credentials()

    def test_mode(self):
        with env():
            self.assertEqual(gw.mode(), "test")
        with env(RAZORPAY_KEY_ID="rzp_live_abc"):
            self.assertEqual(gw.mode(), "live")

    def test_checkout_signature(self):
        sig = hmac_hex("secret123", b"order_1|pay_1")
        self.assertTrue(gw.verify_checkout_signature("order_1", "pay_1", sig, "secret123"))
        self.assertFalse(gw.verify_checkout_signature("order_1", "pay_2", sig, "secret123"))
        self.assertFalse(gw.verify_checkout_signature("order_1", "pay_1", "", "secret123"))
        self.assertFalse(gw.verify_checkout_signature("order_1", "pay_1", "é" * 10, "secret123"))

    def test_webhook_signature(self):
        body = b'{"event": "x"}'
        sig = hmac_hex("whsecret", body)
        self.assertTrue(gw.verify_webhook_signature(body, sig, "whsecret"))
        self.assertFalse(gw.verify_webhook_signature(body + b" ", sig, "whsecret"))
        self.assertFalse(gw.verify_webhook_signature(body, "nope", "whsecret"))

    def test_create_order_request(self):
        long_receipt = "R" * 60
        with env(), mock.patch(
            "integrations.razorpay_gateway.urllib.request.urlopen", return_value=FakeResponse()
        ) as opened:
            result = gw.create_order(amount_paise=120000, receipt=long_receipt, notes={"a": "b"})
        request = opened.call_args[0][0]
        self.assertEqual(result["id"], "order_1")
        self.assertEqual(request.full_url, "https://api.razorpay.com/v1/orders")
        self.assertEqual(request.get_method(), "POST")
        import base64
        expected = "Basic " + base64.b64encode(b"rzp_test_abc:secret123").decode()
        self.assertEqual(request.get_header("Authorization"), expected)
        body = json.loads(request.data)
        self.assertEqual(body["amount"], 120000)
        self.assertEqual(body["currency"], "INR")
        self.assertEqual(len(body["receipt"]), 40)

    def test_http_error_hides_details(self):
        error = urllib.error.HTTPError("https://x.test/?k=SECRET", 401, "no", {}, None)
        with env(), mock.patch("integrations.razorpay_gateway.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(gw.GatewayError) as ctx:
                gw.create_order(amount_paise=100, receipt="r")
        self.assertIn("401", str(ctx.exception))
        self.assertNotIn("SECRET", str(ctx.exception))
        self.assertNotIn("secret123", str(ctx.exception))

    def test_network_error(self):
        with env(), mock.patch("integrations.razorpay_gateway.urllib.request.urlopen",
                               side_effect=urllib.error.URLError("host secret")):
            with self.assertRaises(gw.GatewayError) as ctx:
                gw.create_order(amount_paise=100, receipt="r")
        self.assertNotIn("secret", str(ctx.exception))

    def test_unreadable_answer(self):
        with env(), mock.patch("integrations.razorpay_gateway.urllib.request.urlopen",
                               return_value=FakeResponse(b"<html>")):
            with self.assertRaises(gw.GatewayError):
                gw.create_order(amount_paise=100, receipt="r")

    def test_order_without_id_rejected(self):
        with env(), mock.patch("integrations.razorpay_gateway.urllib.request.urlopen",
                               return_value=FakeResponse(b"{}")):
            with self.assertRaises(gw.GatewayError):
                gw.create_order(amount_paise=100, receipt="r")

    def test_fetch_payment_rejects_bad_id_without_request(self):
        with env(), mock.patch("integrations.razorpay_gateway.urllib.request.urlopen") as opened:
            for bad in ("", "../orders", "pay_1/refunds", "order_1"):
                with self.subTest(value=bad):
                    with self.assertRaises(gw.GatewayError):
                        gw.fetch_payment(bad)
            opened.assert_not_called()

    def test_to_paise(self):
        self.assertEqual(online.to_paise(D("1200.00")), 120000)
        self.assertEqual(online.to_paise(D("0.10")), 10)
        self.assertEqual(online.to_paise(D("99.99")), 9999)


class OnlineBase(FeeBase):
    def setUp(self):
        self.inv1 = self.invoice(self.stu1)
        self.inv2 = self.invoice(self.stu2)
        self.parent1 = self.parent_for(self.stu1, "9444444441")
        self.parent2 = self.parent_for(self.stu2, "9444444442")

    def parent_for(self, student, phone):
        link = student_services.add_guardian(student, name="P", relation="mother", phone=phone)
        user, _pw = student_services.create_guardian_login(link.guardian)
        return user

    def make_order(self, invoice=None, order_id="order_1"):
        invoice = invoice or self.inv1
        due = services.balance(invoice)
        return PaymentOrder.all_objects.create(
            school=self.a, invoice=invoice, amount=due, amount_paise=online.to_paise(due),
            razorpay_order_id=order_id, created_by=self.parent1)

    def entity(self, order, payment_id="pay_1", **override):
        data = {"id": payment_id, "order_id": order.razorpay_order_id,
                "amount": order.amount_paise, "currency": "INR", "status": "captured"}
        data.update(override)
        return data

    def post_callback(self, order, payment_id="pay_1", signature=None):
        if signature is None:
            signature = hmac_hex("secret123", f"{order.razorpay_order_id}|{payment_id}".encode())
        return self.client.post(reverse("fees:online_callback"), {
            "razorpay_order_id": order.razorpay_order_id,
            "razorpay_payment_id": payment_id, "razorpay_signature": signature})

    def webhook_body(self, entity, event="payment.captured"):
        return json.dumps({"event": event, "payload": {"payment": {"entity": entity}}}).encode()

    def post_webhook(self, raw, secret="whsecret", signature=None, client=None):
        if signature is None:
            signature = hmac_hex(secret, raw)
        return (client or self.client).post(
            reverse("fees:online_webhook"), data=raw, content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=signature)


class PortalPayTests(OnlineBase):
    def pay(self, student=None, invoice=None):
        student = student or self.stu1
        invoice = invoice or self.inv1
        return self.client.post(reverse("fees:portal_pay", args=[student.pk, invoice.pk]))

    def test_creates_order_and_checkout(self):
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order",
                               return_value={"id": "order_X"}) as create:
            resp = self.pay()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["checkout"]["amount"], 120000)
        self.assertEqual(resp.context["checkout"]["order_id"], "order_X")
        self.assertEqual(resp.context["checkout"]["key"], "rzp_test_abc")
        self.assertNotIn("secret123", resp.content.decode())
        self.assertEqual(create.call_args.kwargs["amount_paise"], 120000)
        order = PaymentOrder.all_objects.get()
        self.assertEqual((order.invoice_id, order.amount, order.status), (self.inv1.pk, D("1200.00"), "created"))

    def test_open_order_is_reused(self):
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order",
                               return_value={"id": "order_X"}) as create:
            self.pay()
            self.pay()
        self.assertEqual(create.call_count, 1)
        self.assertEqual(PaymentOrder.all_objects.count(), 1)

    def test_amount_is_current_balance(self):
        services.record_payment(self.inv1, amount=D("200"), method="cash")
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order",
                               return_value={"id": "order_X"}):
            resp = self.pay()
        self.assertEqual(resp.context["checkout"]["amount"], 100000)

    def test_not_configured(self):
        self.client.force_login(self.parent1)
        with env(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            resp = self.pay()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(PaymentOrder.all_objects.count(), 0)

    def test_gateway_error_shown_and_nothing_stored(self):
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order",
                               side_effect=gw.GatewayError("Razorpay could not be reached.")):
            resp = self.pay()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(PaymentOrder.all_objects.count(), 0)

    def test_paid_and_cancelled_invoices_refused(self):
        services.record_payment(self.inv1, amount=D("1200"), method="cash")
        services.cancel_invoice(self.inv2, reason="x")
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order") as create:
            self.pay()
            self.client.force_login(self.parent2)
            self.pay(self.stu2, self.inv2)
        create.assert_not_called()
        self.assertEqual(PaymentOrder.all_objects.count(), 0)

    def test_other_childs_invoice_404(self):
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.create_order") as create:
            self.assertEqual(self.pay(self.stu2, self.inv2).status_code, 404)
            self.assertEqual(self.pay(self.stu1, self.inv2).status_code, 404)
        create.assert_not_called()

    def test_staff_forbidden(self):
        self.client.force_login(self.accountant)
        self.assertEqual(self.pay().status_code, 403)

    def test_portal_shows_pay_button_only_when_configured(self):
        self.client.force_login(self.parent1)
        url = reverse("fees:portal_fees", args=[self.stu1.pk])
        with env():
            self.assertContains(self.client.get(url), "online")
        with env(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            self.assertNotContains(self.client.get(url), "Pay 1200")


class CallbackTests(OnlineBase):
    def test_success_records_one_payment(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order)):
            resp = self.post_callback(order)
        self.assertEqual(resp.status_code, 302)
        payment = Payment.all_objects.get(invoice=self.inv1)
        self.assertEqual((payment.amount, payment.method, payment.reference), (D("1200.00"), "online", "pay_1"))
        self.assertIsNone(payment.received_by)
        self.inv1.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(self.inv1.status, "paid")
        self.assertEqual((order.status, order.payment_id), ("paid", payment.pk))
        self.assertTrue(AuditLog.objects.filter(action="ONLINE_PAYMENT_RECEIVED").exists())

    def test_repeat_is_idempotent(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order)):
            self.post_callback(order)
            self.post_callback(order)
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1).count(), 1)

    def test_bad_signature_changes_nothing(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment") as fetch:
            self.post_callback(order, signature="forged")
        fetch.assert_not_called()
        self.assertEqual(Payment.all_objects.count(), 0)
        self.assertTrue(AuditLog.objects.filter(action="ONLINE_PAYMENT_BAD_SIGNATURE").exists())

    def test_authorized_but_not_captured_stays_pending(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order, status="authorized")):
            self.post_callback(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "created")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_gateway_down_during_confirmation(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               side_effect=gw.GatewayError("Razorpay could not be reached.")):
            resp = self.post_callback(order)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_amount_mismatch_goes_to_review(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order, amount=100)):
            self.post_callback(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "needs_review")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_order_id_mismatch_ignored(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order, order_id="order_other")):
            self.post_callback(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "created")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_balance_changed_meanwhile_goes_to_review(self):
        order = self.make_order()
        services.record_payment(self.inv1, amount=D("1200"), method="cash")
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order)):
            self.post_callback(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "needs_review")
        self.assertEqual(order.razorpay_payment_id, "pay_1")
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1).count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="ONLINE_PAYMENT_NEEDS_REVIEW").exists())

    def test_other_parents_order_404(self):
        order = self.make_order()
        self.client.force_login(self.parent2)
        with env():
            self.assertEqual(self.post_callback(order).status_code, 404)

    def test_unknown_order_404(self):
        self.client.force_login(self.parent1)
        resp = self.client.post(reverse("fees:online_callback"), {
            "razorpay_order_id": "order_nope", "razorpay_payment_id": "pay_1", "razorpay_signature": "x"})
        self.assertEqual(resp.status_code, 404)

    def test_get_not_allowed_and_staff_forbidden(self):
        self.client.force_login(self.parent1)
        self.assertEqual(self.client.get(reverse("fees:online_callback")).status_code, 405)
        order = self.make_order()
        self.client.force_login(self.accountant)
        self.assertEqual(self.post_callback(order).status_code, 403)

    def test_not_configured(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            self.post_callback(order)
        self.assertEqual(Payment.all_objects.count(), 0)


class WebhookTests(OnlineBase):
    def test_valid_event_records_payment_without_login(self):
        order = self.make_order()
        with env():
            resp = self.post_webhook(self.webhook_body(self.entity(order)))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1, method="online").count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "paid")

    def test_duplicate_delivery_is_idempotent(self):
        order = self.make_order()
        raw = self.webhook_body(self.entity(order))
        with env():
            self.post_webhook(raw)
            self.post_webhook(raw)
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1).count(), 1)

    def test_callback_then_webhook_gives_one_payment(self):
        order = self.make_order()
        self.client.force_login(self.parent1)
        with env(), mock.patch("integrations.razorpay_gateway.fetch_payment",
                               return_value=self.entity(order)):
            self.post_callback(order)
        self.client.logout()
        with env():
            self.post_webhook(self.webhook_body(self.entity(order)))
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1).count(), 1)

    def test_order_paid_event_also_works(self):
        order = self.make_order()
        with env():
            self.post_webhook(self.webhook_body(self.entity(order), event="order.paid"))
        self.assertEqual(Payment.all_objects.filter(invoice=self.inv1).count(), 1)

    def test_bad_signature_rejected(self):
        order = self.make_order()
        with env():
            resp = self.post_webhook(self.webhook_body(self.entity(order)), signature="forged")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_signature_by_wrong_secret_rejected(self):
        order = self.make_order()
        with env():
            resp = self.post_webhook(self.webhook_body(self.entity(order)), secret="other")
        self.assertEqual(resp.status_code, 400)

    def test_missing_secret_returns_503(self):
        order = self.make_order()
        with env(RAZORPAY_WEBHOOK_SECRET=""):
            resp = self.post_webhook(self.webhook_body(self.entity(order)), signature="x")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_invalid_json_rejected(self):
        with env():
            self.assertEqual(self.post_webhook(b"not json").status_code, 400)

    def test_other_events_ignored(self):
        order = self.make_order()
        with env():
            resp = self.post_webhook(self.webhook_body(self.entity(order), event="payment.failed"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_malformed_payload_ignored(self):
        raw = json.dumps({"event": "payment.captured", "payload": {}}).encode()
        with env():
            self.assertEqual(self.post_webhook(raw).status_code, 200)

    def test_unknown_order_acknowledged(self):
        ghost = {"id": "pay_9", "order_id": "order_ghost", "amount": 100, "currency": "INR", "status": "captured"}
        with env():
            resp = self.post_webhook(self.webhook_body(ghost))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_amount_mismatch_goes_to_review(self):
        order = self.make_order()
        with env():
            self.post_webhook(self.webhook_body(self.entity(order, amount=1)))
        order.refresh_from_db()
        self.assertEqual(order.status, "needs_review")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("fees:online_webhook")).status_code, 405)

    def test_works_without_csrf_token(self):
        order = self.make_order()
        strict = Client(enforce_csrf_checks=True)
        with env():
            resp = self.post_webhook(self.webhook_body(self.entity(order)), client=strict)
        self.assertEqual(resp.status_code, 200)


class StaffScreenTests(OnlineBase):
    def test_accountant_sees_list_with_status(self):
        self.make_order()
        self.client.force_login(self.accountant)
        with env():
            resp = self.client.get(reverse("fees:online_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "order_1".replace("order_1", self.inv1.invoice_no))
        self.assertContains(resp, "test mode")

    def test_list_is_scoped(self):
        services.generate_invoices(
            school=self.b, session=self.session_b, school_class=self.class_b,
            fee_heads=[self.head_b], title="B", due_date=self.today())
        inv_b = Invoice.all_objects.get(school=self.b)
        PaymentOrder.all_objects.create(
            school=self.b, invoice=inv_b, amount=D("500"), amount_paise=50000,
            razorpay_order_id="order_B", note="B-ONLY-NOTE")
        self.make_order()
        self.client.force_login(self.accountant)
        self.assertNotContains(self.client.get(reverse("fees:online_list")), "B-ONLY-NOTE")

    def test_teacher_and_parent_forbidden(self):
        for user in (self.teacher_a, self.parent1):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("fees:online_list")).status_code, 403)

    def review_order(self):
        order = self.make_order()
        order.status = "needs_review"
        order.note = "Invoice was cancelled"
        order.save()
        return order

    def test_admin_resolves_with_note(self):
        order = self.review_order()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:online_resolve", args=[order.pk]), {"note": "Refunded in dashboard"})
        order.refresh_from_db()
        self.assertEqual(order.status, "resolved")
        self.assertIn("Refunded", order.note)
        self.assertTrue(AuditLog.objects.filter(action="ONLINE_PAYMENT_RESOLVED").exists())

    def test_resolve_needs_note(self):
        order = self.review_order()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:online_resolve", args=[order.pk]), {"note": ""})
        order.refresh_from_db()
        self.assertEqual(order.status, "needs_review")

    def test_accountant_cannot_resolve(self):
        order = self.review_order()
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("fees:online_resolve", args=[order.pk]), {"note": "x"})
        self.assertEqual(resp.status_code, 403)

    def test_only_review_orders_can_be_resolved(self):
        order = self.make_order()
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:online_resolve", args=[order.pk]), {"note": "x"})
        order.refresh_from_db()
        self.assertEqual(order.status, "created")