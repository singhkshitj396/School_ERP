from datetime import date

from django.urls import reverse

from apps.core import erp_testkit
from apps.tenants.models import AcademicSession

from .models import SchoolClass, Section


class ClassSectionTests(erp_testkit.BaseERPTest):
    def test_create_class(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:class_create"), {"name": "Class 3", "display_order": "3"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(SchoolClass.all_objects.filter(school=self.a, name="Class 3").exists())

    def test_duplicate_class_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:class_create"), {"name": "class 1", "display_order": "1"})
        self.assertEqual(SchoolClass.all_objects.filter(school=self.a, name__iexact="class 1").count(), 1)

    def test_same_class_name_allowed_in_other_school(self):
        self.client.force_login(self.admin_b)
        self.client.post(reverse("academics:class_create"), {"name": "Class 1", "display_order": "1"})
        self.assertTrue(SchoolClass.all_objects.filter(school=self.b, name="Class 1").exists())

    def test_teacher_cannot_create_class(self):
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("academics:class_create"), {"name": "X", "display_order": "1"})
        self.assertEqual(resp.status_code, 403)

    def test_teacher_can_view_classes(self):
        self.client.force_login(self.teacher_a)
        self.assertEqual(self.client.get(reverse("academics:class_list")).status_code, 200)

    def test_class_list_scoped(self):
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:class_list"))
        self.assertContains(resp, "Class 1")
        self.assertNotContains(resp, "B-Class")

    def test_section_create(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:section_create"), {"school_class": self.class1.pk, "name": "B"})
        self.assertTrue(Section.all_objects.filter(school_class=self.class1, name="B").exists())

    def test_section_with_other_school_class_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:section_create"), {"school_class": self.class_b.pk, "name": "Z"})
        self.assertFalse(Section.all_objects.filter(name="Z").exists())

    def test_duplicate_section_rejected(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:section_create"), {"school_class": self.class1.pk, "name": "a"})
        self.assertEqual(Section.all_objects.filter(school_class=self.class1).count(), 1)

    def test_delete_blocked_when_students_exist(self):
        erp_testkit.make_student(self.a, self.class1, self.sec1)
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:section_delete", args=[self.sec1.pk]))
        self.client.post(reverse("academics:class_delete", args=[self.class1.pk]))
        self.assertTrue(Section.all_objects.filter(pk=self.sec1.pk).exists())
        self.assertTrue(SchoolClass.all_objects.filter(pk=self.class1.pk).exists())

    def test_delete_empty_class(self):
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:class_delete", args=[self.class2.pk]))
        self.assertFalse(SchoolClass.all_objects.filter(pk=self.class2.pk).exists())
        self.assertFalse(Section.all_objects.filter(pk=self.sec2.pk).exists())

    def test_cannot_delete_other_school_class(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:class_delete", args=[self.class_b.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(SchoolClass.all_objects.filter(pk=self.class_b.pk).exists())


class SessionTests(erp_testkit.BaseERPTest):
    def test_create_session_becomes_current(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:session_create"), {
            "name": "2027-28", "start_date": "2027-04-01", "end_date": "2028-03-31", "is_current": "on",
        })
        self.assertEqual(resp.status_code, 302)
        current = AcademicSession.all_objects.filter(school=self.a, is_current=True)
        self.assertEqual(current.count(), 1)
        self.assertEqual(current.first().name, "2027-28")
        self.assertTrue(AcademicSession.all_objects.filter(school=self.b, is_current=True).exists())

    def test_end_before_start_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:session_create"), {
            "name": "bad", "start_date": "2028-03-31", "end_date": "2027-04-01",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(AcademicSession.all_objects.filter(name="bad").exists())

    def test_duplicate_session_name_rejected(self):
        self.client.force_login(self.admin_a)
        resp = self.client.post(reverse("academics:session_create"), {
            "name": "2026-27", "start_date": "2027-04-01", "end_date": "2028-03-31",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AcademicSession.all_objects.filter(school=self.a, name="2026-27").count(), 1)

    def test_set_current(self):
        other = AcademicSession.all_objects.create(
            school=self.a, name="2027-28", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
        )
        self.client.force_login(self.admin_a)
        self.client.post(reverse("academics:session_set_current", args=[other.pk]))
        other.refresh_from_db()
        self.session_a.refresh_from_db()
        self.assertTrue(other.is_current)
        self.assertFalse(self.session_a.is_current)

    def test_session_list_scoped(self):
        AcademicSession.all_objects.create(
            school=self.b, name="B-ONLY-SESSION", start_date=date(2027, 4, 1), end_date=date(2028, 3, 31),
        )
        self.client.force_login(self.admin_a)
        resp = self.client.get(reverse("academics:session_list"))
        self.assertNotContains(resp, "B-ONLY-SESSION")