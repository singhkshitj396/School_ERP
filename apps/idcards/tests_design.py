from datetime import date

from django.urls import reverse

from apps.audit.models import AuditLog
from apps.hr.models import StaffPersonal
from apps.tenants.models import School

from . import services
from .models import CardDesign, IDCard
from .tests import CardBase


class DesignBase(CardBase):
    def design(self, **values):
        obj = services.get_design(self.a)
        for key, value in values.items():
            setattr(obj, key, value)
        obj.save()
        return obj

    def rows(self, card):
        card = IDCard.all_objects.select_related("student", "user").get(pk=card.pk)
        return services.build_cards(self.a, [card], "https://x.test")[0]["rows"]


class RowTests(DesignBase):
    def test_default_design_keeps_the_previous_layout(self):
        self.assertEqual([l for l, _v in self.rows(self.issue_student())],
                         ["Class", "Adm. no", "Gender / Age", "Blood group", "Phone", "Emergency"])
        self.assertEqual([l for l, _v in self.rows(self.issue_staff())],
                         ["Emp. code", "Department", "Joined", "Gender / Age", "Phone", "Emergency"])

    def test_student_fields_follow_the_design_in_a_fixed_order(self):
        self.design(student_fields="guardian,dob,class,bogus")
        rows = self.rows(self.issue_student())
        self.assertEqual([l for l, _v in rows], ["Class", "Date of birth", "Parent"])
        values = dict(rows)
        self.assertEqual((values["Date of birth"], values["Parent"]), ("01-01-2018", "Mr Asha"))

    def test_staff_fields_follow_the_design(self):
        StaffPersonal.all_objects.create(school=self.a, profile=self.profile, date_of_birth=date(1990, 1, 1),
                                         gender="M", emergency_phone="9333333333")
        self.design(staff_fields="dob,emp_code")
        self.assertEqual(self.rows(self.issue_staff()), [("Emp. code", "E1"), ("Date of birth", "01-01-1990")])

    def test_sample_cards_follow_the_design(self):
        self.design(student_fields="class,phone", staff_fields="emp_code")
        student, staff = services.sample_cards(self.a, services.get_design(self.a), "https://x.test")
        self.assertEqual([l for l, _v in student["rows"]], ["Class", "Phone"])
        self.assertEqual([l for l, _v in staff["rows"]], ["Emp. code"])
        self.assertTrue(student["qr"].startswith("data:image/png;base64,"))


class PrintTests(DesignBase):
    def page(self, card):
        self.client.force_login(self.principal)
        return self.client.get(reverse("idcards:print_one", args=[card.pk]))

    def test_defaults(self):
        resp = self.page(self.issue_student())
        self.assertContains(resp, "idc-l")
        self.assertContains(resp, "shape-rect")
        self.assertContains(resp, "If found, please return it to the school.")

    def test_print_page_follows_the_design(self):
        School.objects.filter(pk=self.a.pk).update(address="12 Main Road")
        self.design(orientation="portrait", photo_shape="circle", font_size="large", header_color="#aa0000",
                    footer_text="Return to Gate 2", authority_label="Head of School",
                    show_school_contact_on_back=False)
        resp = self.page(self.issue_student())
        for text in ("idc-p", "shape-circle", "--fs: 7.5pt", "#aa0000", "Return to Gate 2", "Head of School"):
            self.assertContains(resp, text)
        self.assertNotContains(resp, "12 Main Road")
        self.design(show_school_contact_on_back=True, authority_label="", footer_text="")
        resp = self.page(IDCard.all_objects.get())
        self.assertContains(resp, "12 Main Road")
        self.assertNotContains(resp, "Head of School")
        self.assertNotContains(resp, "Return to Gate 2")


class DesignPageTests(DesignBase):
    def data(self, **extra):
        values = {"orientation": "portrait", "photo_shape": "rounded", "font_size": "normal",
                  "header_color": "#112233", "show_school_contact_on_back": "on", "footer_text": "Hello",
                  "authority_label": "Principal", "student_pick": ["class", "phone"], "staff_pick": ["emp_code"]}
        values.update(extra)
        return values

    def test_save_and_audit(self):
        url = reverse("idcards:design")
        self.client.force_login(self.principal)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, self.data()).status_code, 302)
        design = services.get_design(self.a)
        self.assertEqual((design.orientation, design.student_fields, design.staff_fields, design.header_color),
                         ("portrait", "class,phone", "emp_code", "#112233"))
        self.assertTrue(AuditLog.objects.filter(action="ID_CARD_DESIGN_CHANGED").exists())

    def test_invalid_input_changes_nothing(self):
        url = reverse("idcards:design")
        self.client.force_login(self.principal)
        all_student = [k for k, _l in services.STUDENT_FIELDS]
        for extra in ({"header_color": "red"}, {"student_pick": []}, {"student_pick": all_student},
                      {"staff_pick": ["bogus"]}, {"orientation": "diagonal"}):
            with self.subTest(extra=list(extra)):
                self.assertEqual(self.client.post(url, self.data(**extra)).status_code, 200)
        self.assertEqual(services.get_design(self.a).orientation, "landscape")

    def test_each_school_has_its_own_design(self):
        self.client.force_login(self.admin_b)
        self.client.post(reverse("idcards:design"), self.data(orientation="portrait"))
        self.assertEqual(CardDesign.objects.get(school=self.b).orientation, "portrait")
        self.assertEqual(services.get_design(self.a).orientation, "landscape")

    def test_permissions_and_hub_link(self):
        self.client.force_login(self.teacher_a)
        for name in ("design", "design_preview"):
            self.assertEqual(self.client.get(reverse(f"idcards:{name}")).status_code, 403)
        self.assertEqual(self.client.post(reverse("idcards:design"), self.data()).status_code, 403)
        self.client.force_login(self.admin_a)
        self.assertContains(self.client.get(reverse("schoolsettings:hub")), reverse("idcards:design"))
        self.client.logout()
        self.assertEqual(self.client.get(reverse("idcards:design")).status_code, 302)

    def test_preview(self):
        self.design(orientation="portrait")
        self.client.force_login(self.principal)
        resp = self.client.get(reverse("idcards:design_preview"))
        self.assertContains(resp, "Sample Student")
        self.assertContains(resp, "ADM00123")
        self.assertContains(resp, "idc-p")
        self.assertContains(self.client.get(reverse("idcards:design_preview"), {"kind": "staff"}), "Sample Staff")
        self.assertFalse(AuditLog.objects.filter(action="ID_CARDS_PRINTED").exists())