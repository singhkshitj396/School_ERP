from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.students import services as student_services
from apps.tenants.models import AcademicSession

from . import services
from .models import (
    Concession, FeeHead, FeeStructure, Invoice, Payment,
)

PW = erp_testkit.PW
D = Decimal


class FeeBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.session_b = AcademicSession.all_objects.get(school=cls.b)
        role = Role.all_objects.get(school=cls.a, code="accountant")
        cls.accountant = User.objects.create_user(
            "acc", "acc@example.com", PW, school=cls.a, role=role)
        cls.tuition = FeeHead.all_objects.create(school=cls.a, name="Tuition")
        cls.exam_fee = FeeHead.all_objects.create(school=cls.a, name="Exam fee")
        cls.head_b = FeeHead.all_objects.create(school=cls.b, name="Tuition")
        for head, amount in ((cls.tuition, 1000), (cls.exam_fee, 200)):
            FeeStructure.all_objects.create(
                school=cls.a, session=cls.session_a, school_class=cls.class1,
                fee_head=head, amount=D(amount))
        FeeStructure.all_objects.create(
            school=cls.b, session=cls.session_b, school_class=cls.class_b,
            fee_head=cls.head_b, amount=D(500))
        cls.stu1 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.stu2 = erp_testkit.make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.stu_b = erp_testkit.make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)

    def today(self):
        return services.local_today(self.a)

    def generate(self, title="Term 1", heads=None, due_days=30):
        return services.generate_invoices(
            school=self.a, session=self.session_a, school_class=self.class1,
            fee_heads=heads or [self.tuition, self.exam_fee], title=title,
            due_date=self.today() + timedelta(days=due_days))

    def invoice(self, student=None):
        if not Invoice.all_objects.filter(school=self.a).exists():
            self.generate()
        return Invoice.all_objects.get(school=self.a, student=student or self.stu1)

    def pay(self, invoice, amount="500", method="cash", **extra):
        data = {"amount": amount, "method": method, "reference": "",
                "paid_on": self.today().isoformat()}
        data.update(extra)
        return self.client.post(reverse("fees:payment_create", args=[invoice.pk]), data)

    def make_overdue(self, invoice, days=10):
        Invoice.all_objects.filter(pk=invoice.pk).update(
            due_date=self.today() - timedelta(days=days))
        invoice.refresh_from_db()


class SequenceTests(FeeBase):
    def test_numbers_are_sequential_and_per_school(self):
        self.generate()
        numbers = sorted(Invoice.all_objects.filter(school=self.a).values_list("invoice_no", flat=True))
        self.assertEqual(numbers, ["INV-000001", "INV-000002"])
        services.generate_invoices(
            school=self.b, session=self.session_b, school_class=self.class_b,
            fee_heads=[self.head_b], title="B", due_date=self.today() + timedelta(days=5))
        self.assertEqual(Invoice.all_objects.get(school=self.b).invoice_no, "INV-000001")


class HeadTests(FeeBase):
    def test_create_and_duplicate(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:head_create"), {"name": "Library"})
        self.assertTrue(FeeHead.all_objects.filter(school=self.a, name="Library").exists())
        self.client.post(reverse("fees:head_create"), {"name": "library"})
        self.assertEqual(FeeHead.all_objects.filter(school=self.a, name__iexact="library").count(), 1)

    def test_same_name_allowed_in_other_school(self):
        self.assertEqual(FeeHead.all_objects.filter(name="Tuition").count(), 2)

    def test_delete_blocked_when_used(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:head_delete", args=[self.tuition.pk]))
        self.assertTrue(FeeHead.all_objects.filter(pk=self.tuition.pk).exists())

    def test_delete_unused(self):
        spare = FeeHead.all_objects.create(school=self.a, name="Spare")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:head_delete", args=[spare.pk]))
        self.assertFalse(FeeHead.all_objects.filter(pk=spare.pk).exists())

    def test_teacher_forbidden(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("fees:head_list")).status_code, 403)
        self.assertEqual(self.client.post(reverse("fees:head_create"), {"name": "X"}).status_code, 403)

    def test_list_scoped(self):
        FeeHead.all_objects.create(school=self.b, name="B-ONLY")
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("fees:head_list"))
        self.assertContains(resp, "Tuition")
        self.assertNotContains(resp, "B-ONLY")

    def test_cannot_delete_other_school_head(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.post(reverse("fees:head_delete", args=[self.head_b.pk])).status_code, 404)


class StructureTests(FeeBase):
    def data(self, **extra):
        d = {"session": self.session_a.pk, "school_class": self.class2.pk,
             "fee_head": self.tuition.pk, "amount": "1500"}
        d.update(extra)
        return d

    def test_add(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:structure_add"), self.data())
        self.assertTrue(FeeStructure.all_objects.filter(
            school=self.a, school_class=self.class2, fee_head=self.tuition).exists())

    def test_duplicate_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:structure_add"), self.data(school_class=self.class1.pk))
        self.assertEqual(FeeStructure.all_objects.filter(
            school_class=self.class1, fee_head=self.tuition).count(), 1)

    def test_invalid_amounts_rejected(self):
        self.client.force_login(self.accountant)
        for bad in ("0", "-5", "abc", "NaN"):
            with self.subTest(amount=bad):
                self.client.post(reverse("fees:structure_add"), self.data(amount=bad))
                self.assertFalse(FeeStructure.all_objects.filter(school_class=self.class2).exists())

    def test_other_school_class_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:structure_add"), self.data(school_class=self.class_b.pk))
        self.assertFalse(FeeStructure.all_objects.filter(school_class=self.class_b, school=self.a).exists())

    def test_other_school_head_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:structure_add"), self.data(fee_head=self.head_b.pk))
        self.assertFalse(FeeStructure.all_objects.filter(school_class=self.class2).exists())

    def test_delete(self):
        s = FeeStructure.all_objects.get(school_class=self.class1, fee_head=self.exam_fee)
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:structure_delete", args=[s.pk]))
        self.assertFalse(FeeStructure.all_objects.filter(pk=s.pk).exists())


class ConcessionTests(FeeBase):
    def data(self, **extra):
        d = {"admission_no": self.stu1.admission_no, "session": self.session_a.pk,
             "fee_head": self.tuition.pk, "kind": "percent", "value": "50", "reason": "Sibling"}
        d.update(extra)
        return d

    def test_create(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:concession_add"), self.data())
        c = Concession.all_objects.get(student=self.stu1)
        self.assertEqual((c.kind, c.value), ("percent", D("50.00")))

    def test_unknown_admission_no_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:concession_add"), self.data(admission_no="NOPE"))
        self.assertEqual(Concession.all_objects.count(), 0)

    def test_other_school_student_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:concession_add"), self.data(admission_no=self.stu_b.admission_no))
        self.assertEqual(Concession.all_objects.filter(school=self.a).count(), 0 if self.stu_b.admission_no != self.stu1.admission_no else 1)

    def test_percent_over_100_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:concession_add"), self.data(value="150"))
        self.assertEqual(Concession.all_objects.count(), 0)

    def test_duplicate_rejected(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:concession_add"), self.data())
        self.client.post(reverse("fees:concession_add"), self.data(value="10"))
        self.assertEqual(Concession.all_objects.count(), 1)

    def test_teacher_forbidden(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("fees:concession_list")).status_code, 403)


class GenerationTests(FeeBase):
    def test_creates_invoices_with_totals(self):
        self.assertEqual(self.generate(), (2, 0))
        inv = self.invoice(self.stu1)
        self.assertEqual(inv.total_amount, D("1200.00"))
        self.assertEqual(inv.status, "unpaid")
        self.assertEqual(inv.lines.count(), 2)

    def test_rerun_skips_existing(self):
        self.generate()
        self.assertEqual(self.generate(), (0, 2))
        self.assertEqual(Invoice.all_objects.filter(school=self.a).count(), 2)

    def test_different_title_creates_new(self):
        self.generate()
        self.assertEqual(self.generate(title="Term 2"), (2, 0))

    def test_percent_concession_applied(self):
        Concession.all_objects.create(
            school=self.a, student=self.stu1, session=self.session_a, fee_head=self.tuition,
            kind="percent", value=D("50"), reason="x")
        self.generate()
        self.assertEqual(self.invoice(self.stu1).total_amount, D("700.00"))
        self.assertEqual(self.invoice(self.stu2).total_amount, D("1200.00"))
        line = self.invoice(self.stu1).lines.get(description="Tuition")
        self.assertEqual(line.discount, D("500.00"))

    def test_fixed_concession_capped_at_amount(self):
        Concession.all_objects.create(
            school=self.a, student=self.stu1, session=self.session_a, fee_head=self.exam_fee,
            kind="fixed", value=D("5000"), reason="x")
        self.generate()
        self.assertEqual(self.invoice(self.stu1).total_amount, D("1000.00"))

    def test_missing_structure_rejected(self):
        extra = FeeHead.all_objects.create(school=self.a, name="Lab")
        with self.assertRaises(services.FeeError):
            self.generate(heads=[self.tuition, extra])
        self.assertEqual(Invoice.all_objects.count(), 0)

    def test_only_enrolled_students_invoiced(self):
        student_services.change_status(
            student=self.stu2, new_status="withdrawn", reason="Left", user=None)
        self.assertEqual(self.generate(), (1, 0))

    def test_due_before_issue_rejected(self):
        with self.assertRaises(services.FeeError):
            self.generate(due_days=-5)

    def test_view_generates(self):
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("fees:invoice_generate"), {
            "session": self.session_a.pk, "school_class": self.class1.pk,
            "fee_heads": [self.tuition.pk, self.exam_fee.pk], "title": "Term 1",
            "due_date": (self.today() + timedelta(days=30)).isoformat()})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Invoice.all_objects.filter(school=self.a).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="INVOICES_GENERATED").exists())

    def test_view_rejects_other_school_class(self):
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("fees:invoice_generate"), {
            "session": self.session_a.pk, "school_class": self.class_b.pk,
            "fee_heads": [self.tuition.pk], "title": "T",
            "due_date": (self.today() + timedelta(days=30)).isoformat()})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Invoice.all_objects.count(), 0)


class PaymentTests(FeeBase):
    def test_partial_then_full(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        resp = self.pay(inv, "500")
        self.assertEqual(resp.status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "partial")
        self.pay(inv, "700")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.assertEqual(services.paid_total(inv), D("1200.00"))
        self.assertTrue(AuditLog.objects.filter(action="PAYMENT_RECORDED").exists())

    def test_overpayment_rejected(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        self.pay(inv, "1300")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_paid_invoice_rejects_more(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        self.pay(inv, "1200")
        self.pay(inv, "10")
        self.assertEqual(Payment.all_objects.count(), 1)

    def test_invalid_amounts_rejected(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        for bad in ("0", "-5", "abc", "NaN", "Infinity"):
            with self.subTest(amount=bad):
                self.pay(inv, bad)
                self.assertEqual(Payment.all_objects.count(), 0)

    def test_online_method_not_allowed_manually(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        self.pay(inv, "100", method="online")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_future_date_rejected(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        self.pay(inv, "100", paid_on=(self.today() + timedelta(days=2)).isoformat())
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_receipt_numbers_unique(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        self.pay(inv, "100")
        self.pay(inv, "100")
        numbers = list(Payment.all_objects.order_by("id").values_list("receipt_no", flat=True))
        self.assertEqual(numbers, ["RCT-000001", "RCT-000002"])

    def test_cancelled_invoice_rejects_payment(self):
        inv = self.invoice()
        services.cancel_invoice(inv, reason="Duplicate")
        self.client.force_login(self.accountant)
        self.pay(inv, "100")
        self.assertEqual(Payment.all_objects.count(), 0)

    def test_teacher_forbidden(self):
        inv = self.invoice()
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.pay(inv).status_code, 403)

    def test_other_school_invoice_404(self):
        services.generate_invoices(
            school=self.b, session=self.session_b, school_class=self.class_b,
            fee_heads=[self.head_b], title="B", due_date=self.today() + timedelta(days=5))
        inv_b = Invoice.all_objects.get(school=self.b)
        self.client.force_login(self.accountant)
        self.assertEqual(self.pay(inv_b).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("fees:invoice_detail", args=[inv_b.pk])).status_code, 404)

    def test_payment_is_immutable(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        p.amount = D("1")
        with self.assertRaises(ValueError):
            p.save()
        with self.assertRaises(ValueError):
            p.delete()

    def test_receipt_page(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("fees:receipt", args=[p.pk]))
        self.assertContains(resp, p.receipt_no)


class VoidAndCancelTests(FeeBase):
    def test_admin_voids_payment_and_status_reverts(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("1200"), method="cash")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:payment_void", args=[p.pk]), {"reason": "Wrong entry"})
        p.refresh_from_db()
        inv.refresh_from_db()
        self.assertTrue(p.is_void)
        self.assertEqual(inv.status, "unpaid")
        self.assertEqual(services.balance(inv), D("1200.00"))
        self.assertTrue(AuditLog.objects.filter(action="PAYMENT_VOIDED").exists())

    def test_void_requires_reason(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:payment_void", args=[p.pk]), {"reason": ""})
        p.refresh_from_db()
        self.assertFalse(p.is_void)

    def test_accountant_cannot_void(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("fees:payment_void", args=[p.pk]), {"reason": "x"})
        self.assertEqual(resp.status_code, 403)

    def test_double_void_rejected(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        services.void_payment(p, reason="a", user=self.admin_a)
        with self.assertRaises(services.FeeError):
            services.void_payment(p, reason="b", user=self.admin_a)

    def test_cancel_blocked_with_valid_payment(self):
        inv = self.invoice()
        services.record_payment(inv, amount=D("100"), method="cash")
        with self.assertRaises(services.FeeError):
            services.cancel_invoice(inv, reason="x")

    def test_cancel_after_void(self):
        inv = self.invoice()
        p = services.record_payment(inv, amount=D("100"), method="cash")
        services.void_payment(p, reason="x", user=self.admin_a)
        services.cancel_invoice(inv, reason="Duplicate")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "cancelled")

    def test_cancel_view_needs_void_permission(self):
        inv = self.invoice()
        self.client.force_login(self.accountant)
        resp = self.client.post(reverse("fees:invoice_cancel", args=[inv.pk]), {"reason": "x"})
        self.assertEqual(resp.status_code, 403)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("fees:invoice_cancel", args=[inv.pk]), {"reason": "x"})
        inv.refresh_from_db()
        self.assertEqual(inv.status, "cancelled")

    def test_cancelled_invoice_can_be_regenerated(self):
        inv = self.invoice(self.stu1)
        services.cancel_invoice(inv, reason="Wrong amount")
        self.assertEqual(self.generate(), (1, 1))


class LateFeeTests(FeeBase):
    def configure(self, per_day="10", grace=2, cap="50"):
        cfg = services.get_settings(self.a)
        cfg.late_fee_per_day, cfg.grace_days, cfg.max_late_fee = D(per_day), grace, D(cap)
        cfg.save()

    def test_applies_with_grace_and_cap(self):
        self.configure()
        inv = self.invoice()
        self.make_overdue(inv, days=10)
        self.assertEqual(services.apply_late_fee(inv), D("50.00"))  # 8 days x 10 = 80, capped
        inv.refresh_from_db()
        self.assertEqual(inv.total_amount, D("1250.00"))
        self.assertTrue(inv.late_fee_applied)
        self.assertTrue(inv.lines.filter(is_late_fee=True).exists())

    def test_without_cap(self):
        self.configure(cap="0")
        inv = self.invoice()
        self.make_overdue(inv, days=10)
        self.assertEqual(services.apply_late_fee(inv), D("80.00"))

    def test_only_once(self):
        self.configure()
        inv = self.invoice()
        self.make_overdue(inv)
        services.apply_late_fee(inv)
        with self.assertRaises(services.FeeError):
            services.apply_late_fee(inv)

    def test_not_overdue_rejected(self):
        self.configure()
        with self.assertRaises(services.FeeError):
            services.apply_late_fee(self.invoice())

    def test_within_grace_rejected(self):
        self.configure(grace=5)
        inv = self.invoice()
        self.make_overdue(inv, days=3)
        with self.assertRaises(services.FeeError):
            services.apply_late_fee(inv)

    def test_zero_rate_rejected(self):
        self.configure(per_day="0")
        inv = self.invoice()
        self.make_overdue(inv)
        with self.assertRaises(services.FeeError):
            services.apply_late_fee(inv)

    def test_paid_invoice_rejected(self):
        self.configure()
        inv = self.invoice()
        self.make_overdue(inv)
        services.record_payment(inv, amount=D("1200"), method="cash")
        with self.assertRaises(services.FeeError):
            services.apply_late_fee(inv)

    def test_partial_stays_partial_after_late_fee(self):
        self.configure()
        inv = self.invoice()
        self.make_overdue(inv)
        services.record_payment(inv, amount=D("1200") - D("100"), method="cash")
        services.apply_late_fee(inv)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "partial")

    def test_settings_view(self):
        self.client.force_login(self.accountant)
        self.client.post(reverse("fees:settings"), {
            "late_fee_per_day": "5", "grace_days": "3", "max_late_fee": "100"})
        cfg = services.get_settings(self.a)
        self.assertEqual((cfg.late_fee_per_day, cfg.grace_days), (D("5.00"), 3))
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("fees:settings")).status_code, 403)


class ListTests(FeeBase):
    def test_list_scoped_and_filtered(self):
        self.generate()
        services.generate_invoices(
            school=self.b, session=self.session_b, school_class=self.class_b,
            fee_heads=[self.head_b], title="B", due_date=self.today() + timedelta(days=5))
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("fees:invoice_list"))
        self.assertContains(resp, "Asha")
        self.assertNotContains(resp, "Bob")
        resp = self.client.get(reverse("fees:invoice_list"), {"q": "Ben"})
        self.assertContains(resp, "Ben")
        self.assertNotContains(resp, "Asha")

    def test_overdue_filter(self):
        self.generate()
        self.make_overdue(self.invoice(self.stu1))
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("fees:invoice_list"), {"overdue": "1"})
        self.assertContains(resp, "Asha")
        self.assertNotContains(resp, "Ben")

    def test_balance_shown(self):
        inv = self.invoice()
        services.record_payment(inv, amount=D("200"), method="cash")
        self.client.force_login(self.accountant)
        resp = self.client.get(reverse("fees:invoice_list"))
        rows = {i.pk: i for i in resp.context["page"]}
        self.assertEqual(rows[inv.pk].balance, D("1000.00"))

    def test_teacher_and_anonymous(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("fees:invoice_list")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("fees:invoice_list")).status_code, 302)


class PortalFeeTests(FeeBase):
    def parent_for(self, student, phone="9444444444"):
        link = student_services.add_guardian(student, name="P", relation="mother", phone=phone)
        user, _pw = student_services.create_guardian_login(link.guardian)
        return user

    def test_parent_sees_only_own_child(self):
        inv1, inv2 = self.invoice(self.stu1), self.invoice(self.stu2)
        parent = self.parent_for(self.stu1)
        self.client.force_login(parent)
        resp = self.client.get(reverse("fees:portal_fees", args=[self.stu1.pk]))
        self.assertContains(resp, inv1.invoice_no)
        self.assertNotContains(resp, inv2.invoice_no)
        self.assertEqual(
            self.client.get(reverse("fees:portal_fees", args=[self.stu2.pk])).status_code, 404)

    def test_cancelled_invoice_hidden(self):
        inv = self.invoice(self.stu1)
        services.cancel_invoice(inv, reason="x")
        self.client.force_login(self.parent_for(self.stu1))
        resp = self.client.get(reverse("fees:portal_fees", args=[self.stu1.pk]))
        self.assertNotContains(resp, inv.invoice_no)

    def test_receipt_access(self):
        inv1, inv2 = self.invoice(self.stu1), self.invoice(self.stu2)
        p1 = services.record_payment(inv1, amount=D("100"), method="cash")
        p2 = services.record_payment(inv2, amount=D("100"), method="cash")
        self.client.force_login(self.parent_for(self.stu1))
        ok = self.client.get(reverse("fees:portal_receipt", args=[self.stu1.pk, p1.pk]))
        self.assertEqual(ok.status_code, 200)
        other = self.client.get(reverse("fees:portal_receipt", args=[self.stu1.pk, p2.pk]))
        self.assertEqual(other.status_code, 404)

    def test_voided_receipt_hidden(self):
        inv = self.invoice(self.stu1)
        p = services.record_payment(inv, amount=D("100"), method="cash")
        services.void_payment(p, reason="x", user=self.admin_a)
        self.client.force_login(self.parent_for(self.stu1))
        resp = self.client.get(reverse("fees:portal_receipt", args=[self.stu1.pk, p.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_parent_cannot_open_staff_pages(self):
        inv = self.invoice(self.stu1)
        self.client.force_login(self.parent_for(self.stu1))
        self.assertEqual(self.client.get(reverse("fees:invoice_list")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("fees:invoice_detail", args=[inv.pk])).status_code, 403)