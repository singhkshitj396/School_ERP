from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import Role, User
from apps.attendance import services as att
from apps.audit.models import AuditLog
from apps.core import erp_testkit
from apps.students import services as student_services

from . import services
from .models import Book, BookCopy, Loan
from apps.students.models import Student

D = Decimal
PW = erp_testkit.PW
make_student = erp_testkit.make_student


class LibBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = lambda school, code: Role.all_objects.get(school=school, code=code)
        cls.librarian = User.objects.create_user(
            "lib", "lib@example.com", PW, school=cls.a, role=role(cls.a, "librarian"))
        cls.principal = User.objects.create_user(
            "princ", "pr@example.com", PW, school=cls.a, role=role(cls.a, "principal"))
        cls.accountant = User.objects.create_user(
            "acc", "acc@example.com", PW, school=cls.a, role=role(cls.a, "accountant"))
        cls.s1 = make_student(cls.a, cls.class1, cls.sec1, first="Asha", roll=1)
        cls.s2 = make_student(cls.a, cls.class1, cls.sec1, first="Ben", roll=2)
        cls.s_b = make_student(cls.b, cls.class_b, cls.sec_b, first="Bob", roll=1)
        cls.book = Book.all_objects.create(school=cls.a, title="Maths Basics", author="R. Sharma")
        cls.copies = services.add_copies(cls.book, 4)
        cls.book_b = Book.all_objects.create(school=cls.b, title="B Book")
        cls.copy_b = services.add_copies(cls.book_b, 1)[0]

    def today(self):
        return att.local_today(self.a)

    def issue(self, copy=None, kind="student", ident=None):
        return services.issue_book(
            school=self.a, accession_no=(copy or self.copies[0]).accession_no, kind=kind,
            ident=ident or self.s1.admission_no, by=self.librarian)

    def ret(self, copy=None):
        return services.return_book(
            school=self.a, accession_no=(copy or self.copies[0]).accession_no, by=self.librarian)

    def make_overdue(self, loan, days=5):
        Loan.all_objects.filter(pk=loan.pk).update(due_date=self.today() - timedelta(days=days))
        loan.refresh_from_db()

    def set_cfg(self, **values):
        cfg = services.get_settings(self.a)
        for key, value in values.items():
            setattr(cfg, key, value)
        cfg.save()


class CatalogueTests(LibBase):
    def test_accession_numbers_are_per_school(self):
        self.assertEqual([c.accession_no for c in self.copies],
                         ["ACC000001", "ACC000002", "ACC000003", "ACC000004"])
        self.assertEqual(self.copy_b.accession_no, "ACC000001")

    def test_create_book_view(self):
        self.client.force_login(self.librarian)
        resp = self.client.post(reverse("library:book_create"), {
            "title": " Science ", "author": "X", "isbn": "", "category": "Sci", "publisher": "", "copies": "2"})
        self.assertEqual(resp.status_code, 302)
        book = Book.all_objects.get(school=self.a, title="Science")
        self.assertEqual(BookCopy.all_objects.filter(book=book).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="BOOK_CREATED").exists())

    def test_invalid_book_input(self):
        self.client.force_login(self.librarian)
        for data in ({"title": "", "copies": "1"}, {"title": "T", "copies": "51"}, {"title": "T", "copies": "-1"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(reverse("library:book_create"), data).status_code, 200)
        self.assertEqual(Book.all_objects.filter(school=self.a).count(), 1)

    def test_list_counts_search_and_scope(self):
        self.issue()
        self.client.force_login(self.librarian)
        resp = self.client.get(reverse("library:book_list"))
        row = [b for b in resp.context["page"] if b.pk == self.book.pk][0]
        self.assertEqual((row.total, row.available), (4, 3))
        self.assertNotContains(resp, "B Book")
        self.assertContains(self.client.get(reverse("library:book_list"), {"q": "sharma"}), "Maths Basics")
        self.assertNotContains(self.client.get(reverse("library:book_list"), {"q": "zzz"}), "Maths Basics")

    def test_add_copies_view_and_limits(self):
        self.client.force_login(self.librarian)
        self.client.post(reverse("library:copies_add", args=[self.book.pk]), {"count": "2"})
        self.assertEqual(BookCopy.all_objects.filter(book=self.book).count(), 6)
        self.client.post(reverse("library:copies_add", args=[self.book.pk]), {"count": "99"})
        self.client.post(reverse("library:copies_add", args=[self.book.pk]), {"count": "abc"})
        self.assertEqual(BookCopy.all_objects.filter(book=self.book).count(), 6)

    def test_withdraw_and_restore(self):
        self.client.force_login(self.librarian)
        url = reverse("library:copy_action", args=[self.copies[1].pk])
        self.client.post(url, {"action": "withdraw"})
        self.copies[1].refresh_from_db()
        self.assertEqual(self.copies[1].status, "withdrawn")
        with self.assertRaises(services.LibraryError):
            self.issue(self.copies[1])
        self.client.post(url, {"action": "restore"})
        self.copies[1].refresh_from_db()
        self.assertEqual(self.copies[1].status, "available")

    def test_issued_copy_cannot_be_withdrawn(self):
        self.issue()
        with self.assertRaises(services.LibraryError):
            services.set_copy_status(self.copies[0], "withdraw")

    def test_other_school_book_404_and_edit(self):
        self.client.force_login(self.librarian)
        self.assertEqual(self.client.get(reverse("library:book_detail", args=[self.book_b.pk])).status_code, 404)
        resp = self.client.post(reverse("library:book_edit", args=[self.book.pk]), {
            "title": "Maths 2", "author": "", "isbn": "", "category": "", "publisher": ""})
        self.assertEqual(resp.status_code, 302)
        self.book.refresh_from_db()
        self.assertEqual(self.book.title, "Maths 2")


class IssueTests(LibBase):
    def test_student_loan_dates_and_copy_status(self):
        loan = self.issue()
        self.assertEqual(loan.due_date, self.today() + timedelta(days=14))
        self.copies[0].refresh_from_db()
        self.assertEqual(self.copies[0].status, "issued")
        self.assertEqual((loan.student_id, loan.user_id), (self.s1.pk, None))

    def test_staff_loan_by_username(self):
        loan = self.issue(kind="staff", ident="TEACHER_A")
        self.assertEqual(loan.user_id, self.teacher_a.pk)
        self.assertEqual(loan.due_date, self.today() + timedelta(days=30))

    def test_accession_is_case_insensitive(self):
        loan = services.issue_book(school=self.a, accession_no=" acc000001 ", kind="student",
                                   ident=self.s1.admission_no.lower(), by=self.librarian)
        self.assertEqual(loan.copy_id, self.copies[0].pk)

    def test_rejections(self):
        self.issue()
        cases = [
            ("unknown copy", dict(copy=type("C", (), {"accession_no": "NOPE"})())),
            ("already issued", dict(copy=self.copies[0], ident=self.s2.admission_no)),
            ("unknown student", dict(copy=self.copies[1], ident="ZZZ")),
            ("blank borrower", dict(copy=self.copies[1], ident=" ")),
            ("bad kind", dict(copy=self.copies[1], kind="robot")),
            ("unknown staff", dict(copy=self.copies[1], kind="staff", ident="nobody")),
        ]
        for label, kwargs in cases:
            with self.subTest(case=label):
                with self.assertRaises(services.LibraryError):
                    self.issue(**kwargs)

    def test_other_school_data_is_invisible(self):
        extras = services.add_copies(self.book_b, 4)        # ACC000002..ACC000005 in School B
        only_b = extras[-1]
        self.assertEqual(only_b.accession_no, "ACC000005")  # School A only has ACC000001..4
        with self.assertRaises(services.LibraryError):
            services.issue_book(school=self.a, accession_no=only_b.accession_no, kind="student",
                                ident=self.s1.admission_no, by=self.librarian)
        Student.all_objects.filter(pk=self.s_b.pk).update(admission_no="BOB-ONLY")
        loans_before = Loan.all_objects.count()
        with self.assertRaises(services.LibraryError):
            self.issue(self.copies[0], ident="BOB-ONLY")
        self.assertEqual(Loan.all_objects.count(), loans_before)

    def test_not_enrolled_student_and_inactive_book(self):
        student_services.change_status(student=self.s2, new_status="withdrawn", reason="x", user=None)
        with self.assertRaises(services.LibraryError):
            self.issue(ident=self.s2.admission_no)
        Book.all_objects.filter(pk=self.book.pk).update(is_active=False)
        with self.assertRaises(services.LibraryError):
            self.issue()

    def test_parent_login_cannot_borrow_as_staff(self):
        link = student_services.add_guardian(self.s1, name="P", relation="mother", phone="9444444444")
        user, _pw = student_services.create_guardian_login(link.guardian)
        with self.assertRaises(services.LibraryError):
            self.issue(kind="staff", ident=user.username)

    def test_book_limit(self):
        self.issue(self.copies[0])
        self.issue(self.copies[1])
        with self.assertRaises(services.LibraryError):
            self.issue(self.copies[2])
        self.set_cfg(student_max_books=3)
        self.issue(self.copies[2])

    def test_overdue_and_unpaid_fine_block_new_loans(self):
        loan = self.issue(self.copies[0])
        self.make_overdue(loan)
        with self.assertRaises(services.LibraryError):
            self.issue(self.copies[1])
        self.set_cfg(fine_per_day=D("2"))
        self.ret(self.copies[0])
        with self.assertRaises(services.LibraryError):
            self.issue(self.copies[1])
        services.settle_fine(Loan.all_objects.get(pk=loan.pk), action="paid")
        self.issue(self.copies[1])

    def test_issue_view(self):
        self.client.force_login(self.librarian)
        resp = self.client.post(reverse("library:issue"), {
            "accession": self.copies[0].accession_no, "kind": "student", "ident": self.s1.admission_no})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Loan.all_objects.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="BOOK_ISSUED").exists())


class ReturnRenewTests(LibBase):
    def test_on_time_return_has_no_fine(self):
        self.set_cfg(fine_per_day=D("2"))
        self.issue()
        loan = self.ret()
        self.assertEqual((loan.closed_on, loan.outcome, loan.fine_amount, loan.fine_status),
                         (self.today(), "returned", D("0.00"), "none"))
        self.copies[0].refresh_from_db()
        self.assertEqual(self.copies[0].status, "available")

    def test_late_return_fine(self):
        self.set_cfg(fine_per_day=D("2"))
        loan = self.issue()
        self.make_overdue(loan, days=5)
        done = self.ret()
        self.assertEqual((done.fine_amount, done.fine_status), (D("10.00"), "due"))

    def test_late_without_rate_has_no_fine(self):
        loan = self.issue()
        self.make_overdue(loan)
        self.assertEqual(self.ret().fine_status, "none")

    def test_return_of_unissued_copy_and_double_return(self):
        with self.assertRaises(services.LibraryError):
            self.ret(self.copies[2])
        self.issue()
        self.ret()
        with self.assertRaises(services.LibraryError):
            self.ret()

    def test_return_view_audit(self):
        self.issue()
        self.client.force_login(self.librarian)
        self.client.post(reverse("library:return"), {"accession": self.copies[0].accession_no})
        self.assertTrue(AuditLog.objects.filter(action="BOOK_RETURNED").exists())

    def test_renew(self):
        loan = self.issue()
        before = loan.due_date
        self.assertEqual(services.renew_loan(loan).due_date, before + timedelta(days=14))
        with self.assertRaises(services.LibraryError):
            services.renew_loan(loan)
        self.set_cfg(max_renewals=2)
        self.assertEqual(services.renew_loan(loan).renewals, 2)

    def test_overdue_and_closed_loans_cannot_be_renewed(self):
        loan = self.issue()
        self.make_overdue(loan)
        with self.assertRaises(services.LibraryError):
            services.renew_loan(loan)
        self.ret()
        with self.assertRaises(services.LibraryError):
            services.renew_loan(loan)

    def test_renew_view(self):
        loan = self.issue()
        self.client.force_login(self.librarian)
        self.client.post(reverse("library:renew", args=[loan.pk]))
        loan.refresh_from_db()
        self.assertEqual(loan.renewals, 1)


class LostAndFineTests(LibBase):
    def test_lost_sets_fine_and_copy_status_and_restore(self):
        loan = self.issue()
        done = services.mark_lost(loan, cost="150", note="Lost at home")
        self.assertEqual((done.outcome, done.fine_amount, done.fine_status), ("lost", D("150.00"), "due"))
        self.copies[0].refresh_from_db()
        self.assertEqual(self.copies[0].status, "lost")
        services.set_copy_status(self.copies[0], "restore")
        self.copies[0].refresh_from_db()
        self.assertEqual(self.copies[0].status, "available")

    def test_lost_cost_validation(self):
        loan = self.issue()
        for bad in ("abc", "-1", "NaN", "Infinity", "999999999"):
            with self.subTest(cost=bad):
                with self.assertRaises(services.LibraryError):
                    services.mark_lost(loan, cost=bad)
        self.assertEqual(services.mark_lost(loan, cost="0").fine_status, "none")
        with self.assertRaises(services.LibraryError):
            services.mark_lost(loan, cost="5")

    def test_settle_fine_rules(self):
        self.set_cfg(fine_per_day=D("1"))
        loan = self.issue()
        self.make_overdue(loan)
        done = self.ret()
        with self.assertRaises(services.LibraryError):
            services.settle_fine(done, action="waived", note="")
        with self.assertRaises(services.LibraryError):
            services.settle_fine(done, action="bogus")
        self.assertEqual(services.settle_fine(done, action="waived", note="Poor family").fine_status, "waived")
        with self.assertRaises(services.LibraryError):
            services.settle_fine(done, action="paid")

    def test_views_for_lost_and_fine(self):
        loan = self.issue()
        self.client.force_login(self.librarian)
        self.client.post(reverse("library:lost", args=[loan.pk]), {"cost": "80", "note": "x"})
        loan.refresh_from_db()
        self.assertEqual(loan.fine_status, "due")
        self.client.post(reverse("library:fine", args=[loan.pk]), {"action": "paid"})
        loan.refresh_from_db()
        self.assertEqual(loan.fine_status, "paid")
        self.assertTrue(AuditLog.objects.filter(action="LIBRARY_FINE_SETTLED").exists())


class LoanListTests(LibBase):
    def test_filters_and_scope(self):
        late = self.issue(self.copies[0], ident=self.s1.admission_no)
        self.make_overdue(late)
        self.issue(self.copies[1], ident=self.s2.admission_no)
        self.client.force_login(self.librarian)
        names = lambda **p: {l.borrower_name for l in self.client.get(reverse("library:loans"), p).context["page"]}
        self.assertEqual(names(), {"Asha Pupil", "Ben Pupil"})
        self.assertEqual(names(status="overdue"), {"Asha Pupil"})
        self.assertEqual(names(q="Ben"), {"Ben Pupil"})
        self.assertEqual(names(status="returned"), set())
        row = [l for l in self.client.get(reverse("library:loans"), {"status": "overdue"}).context["page"]][0]
        self.assertEqual(row.days_late, 5)

    def test_other_school_loans_are_hidden(self):
        loan_b = Loan.all_objects.create(
            school=self.b, copy=self.copy_b, student=self.s_b, issued_on=self.today(),
            due_date=self.today())
        self.client.force_login(self.librarian)
        self.assertNotContains(self.client.get(reverse("library:loans"), {"status": "all"}), "Bob Pupil")
        self.assertEqual(self.client.post(reverse("library:renew", args=[loan_b.pk])).status_code, 404)

    def test_loan_integrity(self):
        loan = self.issue()
        with self.assertRaises(ValueError):
            loan.delete()
        with self.assertRaises(ValueError):
            Loan.all_objects.create(school=self.a, copy=self.copies[1], issued_on=self.today(),
                                    due_date=self.today())
        with self.assertRaises(ValueError):
            Loan.all_objects.create(school=self.a, copy=self.copy_b, student=self.s1,
                                    issued_on=self.today(), due_date=self.today())


class PermissionTests(LibBase):
    def test_access_matrix(self):
        self.issue()
        loan = Loan.all_objects.get()
        rows = [
            (self.teacher_a, 403, 403, 403), (self.accountant, 403, 403, 403),
            (self.principal, 200, 403, 403), (self.librarian, 200, 200, 200),
        ]
        for user, view, circ, manage in rows:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("library:loans")).status_code, view)
                self.assertEqual(self.client.get(reverse("library:circulation")).status_code, circ)
                self.assertEqual(self.client.get(reverse("library:settings")).status_code, manage)
                self.assertEqual(self.client.post(reverse("library:renew", args=[loan.pk])).status_code,
                                 403 if circ == 403 else 302)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("library:book_list")).status_code, 302)

    def test_principal_cannot_manage_books(self):
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(reverse("library:book_create")).status_code, 403)

    def test_settings_edit(self):
        self.client.force_login(self.librarian)
        resp = self.client.post(reverse("library:settings"), {
            "student_loan_days": "7", "staff_loan_days": "20", "student_max_books": "3",
            "staff_max_books": "6", "max_renewals": "2", "fine_per_day": "1.50"})
        self.assertEqual(resp.status_code, 302)
        cfg = services.get_settings(self.a)
        self.assertEqual((cfg.student_loan_days, cfg.fine_per_day), (7, D("1.50")))
        bad = self.client.post(reverse("library:settings"), {
            "student_loan_days": "0", "staff_loan_days": "20", "student_max_books": "3",
            "staff_max_books": "6", "max_renewals": "2", "fine_per_day": "-1"})
        self.assertEqual(bad.status_code, 200)


class DashboardTests(LibBase):
    def test_stats_and_dashboard_cards(self):
        self.set_cfg(fine_per_day=D("2"))
        late = self.issue(self.copies[0])
        self.make_overdue(late)
        self.issue(self.copies[1], ident=self.s2.admission_no)
        stats = services.dashboard_stats(self.a)
        self.assertEqual((stats["out"], stats["overdue"], stats["fines_due"]), (2, 1, D("0")))
        self.ret(self.copies[0])
        self.assertEqual(services.dashboard_stats(self.a)["fines_due"], D("10.00"))
        self.client.force_login(self.principal)
        resp = self.client.get(reverse("dashboard:home"))
        cards = dict(resp.context["cards"])
        self.assertEqual((cards["Books out"], cards["Overdue books"]), (1, 0))
        self.assertIn("Library: books out", [w["title"] for w in resp.context["charts"]])
        self.assertEqual(services.dashboard_stats(self.b)["out"], 0)

    def test_teacher_sees_no_library_widgets(self):
        self.client.force_login(self.teacher_a)
        titles = [w["title"] for w in self.client.get(reverse("dashboard:home")).context["charts"]]
        self.assertNotIn("Library: books out", titles)