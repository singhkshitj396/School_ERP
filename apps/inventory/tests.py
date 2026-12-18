from django.urls import reverse

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core import erp_testkit

from . import services
from .models import Asset, Item, StockMovement

PW = erp_testkit.PW


class InvBase(erp_testkit.BaseERPTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = Role.all_objects.create(
            school=cls.a, name="Store", code="store",
            permissions=["inventory.view", "inventory.manage", "inventory.stock"])
        cls.store = User.objects.create_user("store", "s@example.com", PW, school=cls.a, role=role)
        cls.principal = User.objects.create_user(
            "pr", "pr@example.com", PW, school=cls.a,
            role=Role.all_objects.get(school=cls.a, code="principal"))
        cls.item = Item.all_objects.create(school=cls.a, name="Chalk", code="CHK", reorder_level=5)
        cls.item_b = Item.all_objects.create(school=cls.b, name="B item", code="CHK")

    def move(self, kind, qty, note="", item=None):
        return services.record_movement(item or self.item, kind=kind, quantity=qty, note=note)


class ItemTests(InvBase):
    def item_data(self, **extra):
        data = {"name": "Pens", "code": " pen-1 ", "category": "", "unit": "box",
                "reorder_level": "3", "opening_stock": "20", "is_active": "on"}
        data.update(extra)
        return data

    def test_create_with_opening_stock(self):
        self.client.force_login(self.store)
        resp = self.client.post(reverse("inventory:item_create"), self.item_data())
        self.assertEqual(resp.status_code, 302)
        item = Item.all_objects.get(school=self.a, code="PEN-1")
        self.assertEqual(item.quantity, 20)
        move = StockMovement.all_objects.get(item=item)
        self.assertEqual((move.delta, move.balance_after, move.note), (20, 20, "Opening stock"))
        self.assertTrue(AuditLog.objects.filter(action="ITEM_CREATED").exists())

    def test_duplicate_code_and_negative_reorder_rejected(self):
        self.client.force_login(self.store)
        self.assertEqual(self.client.post(reverse("inventory:item_create"), self.item_data(code="chk")).status_code, 200)
        self.assertEqual(self.client.post(reverse("inventory:item_create"), self.item_data(reorder_level="-1")).status_code, 200)
        self.assertEqual(Item.all_objects.filter(school=self.a).count(), 1)

    def test_edit_keeps_quantity(self):
        self.move("in", 7)
        self.client.force_login(self.store)
        resp = self.client.post(reverse("inventory:item_edit", args=[self.item.pk]), {
            "name": "White chalk", "code": "CHK", "category": "Class", "unit": "box",
            "reorder_level": "2", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual((self.item.name, self.item.quantity), ("White chalk", 7))

    def test_other_school_is_hidden(self):
        self.client.force_login(self.store)
        for name in ("item_detail", "item_edit"):
            self.assertEqual(self.client.get(reverse(f"inventory:{name}", args=[self.item_b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("inventory:item_move", args=[self.item_b.pk]),
                                          {"kind": "in", "quantity": "1"}).status_code, 404)
        self.assertNotContains(self.client.get(reverse("inventory:items")), "B item")

    def test_list_low_filter(self):
        self.move("in", 3)
        Item.all_objects.create(school=self.a, name="Pens", code="PEN", reorder_level=5, quantity=50)
        self.client.force_login(self.store)
        names = lambda **p: {i.name for i in self.client.get(reverse("inventory:items"), p).context["page"]}
        self.assertEqual(names(), {"Chalk", "Pens"})
        self.assertEqual(names(low="1"), {"Chalk"})
        self.assertEqual(names(q="pen"), {"Pens"})


class MovementTests(InvBase):
    def test_in_out_balance(self):
        self.assertEqual(self.move("in", 10).balance_after, 10)
        m = self.move("out", "4", note="Class 3")
        self.assertEqual((m.delta, m.balance_after), (-4, 6))
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 6)

    def test_out_cannot_exceed_stock(self):
        self.move("in", 3)
        with self.assertRaises(services.InventoryError):
            self.move("out", 4)
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 3)

    def test_invalid_quantities(self):
        for kind in ("in", "out"):
            for bad in ("0", "-1", "abc", "1.5", "", "99999999", "\u00b2"):
                with self.subTest(kind=kind, qty=bad):
                    with self.assertRaises(services.InventoryError):
                        self.move(kind, bad)
        self.assertEqual(StockMovement.all_objects.count(), 0)

    def test_adjustment_rules(self):
        self.move("in", 10)
        with self.assertRaises(services.InventoryError):
            self.move("adjust", 4)                     # note required
        with self.assertRaises(services.InventoryError):
            self.move("adjust", 10, note="count")      # no change
        self.assertEqual(self.move("adjust", 4, note="Stock count").delta, -6)
        self.assertEqual(self.move("adjust", 0, note="All used").balance_after, 0)

    def test_maximum_and_inactive_and_bad_kind(self):
        self.move("in", 9999999)
        with self.assertRaises(services.InventoryError):
            self.move("in", 2)
        with self.assertRaises(services.InventoryError):
            self.move("steal", 1)
        Item.all_objects.filter(pk=self.item.pk).update(is_active=False)
        with self.assertRaises(services.InventoryError):
            self.move("in", 1)

    def test_movements_are_immutable(self):
        m = self.move("in", 5)
        m.delta = 1
        with self.assertRaises(ValueError):
            m.save()
        with self.assertRaises(ValueError):
            m.delete()

    def test_view_and_permissions(self):
        self.client.force_login(self.store)
        resp = self.client.post(reverse("inventory:item_move", args=[self.item.pk]),
                                {"kind": "in", "quantity": "12", "note": "Delivery"})
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 12)
        self.assertTrue(AuditLog.objects.filter(action="STOCK_MOVED").exists())
        self.client.post(reverse("inventory:item_move", args=[self.item.pk]), {"kind": "out", "quantity": "99"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 12)
        for user in (self.principal, self.teacher_a):
            self.client.force_login(user)
            self.assertEqual(self.client.post(reverse("inventory:item_move", args=[self.item.pk]),
                                              {"kind": "in", "quantity": "1"}).status_code, 403)


class AssetTests(InvBase):
    def data(self, **extra):
        d = {"name": "Projector", "category": "Electronics", "location": "Lab",
             "purchase_date": "2025-01-10", "cost": "25000.00", "note": ""}
        d.update(extra)
        return d

    def test_tags_are_sequential_per_school(self):
        self.client.force_login(self.store)
        self.client.post(reverse("inventory:asset_create"), self.data())
        self.client.post(reverse("inventory:asset_create"), self.data(name="Printer"))
        self.assertEqual(list(Asset.all_objects.filter(school=self.a).values_list("tag", flat=True)),
                         ["AST000001", "AST000002"])
        other = services.create_asset(Asset(school=self.b, name="B thing"))
        self.assertEqual(other.tag, "AST000001")

    def test_invalid_input(self):
        self.client.force_login(self.store)
        for extra in ({"purchase_date": "2999-01-01"}, {"cost": "-5"}, {"name": ""}):
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post(reverse("inventory:asset_create"), self.data(**extra)).status_code, 200)
        self.assertEqual(Asset.all_objects.count(), 0)

    def test_status_flow(self):
        asset = services.create_asset(Asset(school=self.a, name="Fan"))
        self.assertEqual(services.set_asset_status(asset, "repair", "Noisy").status, "repair")
        self.assertEqual(services.set_asset_status(asset, "in_use").status, "in_use")
        with self.assertRaises(services.InventoryError):
            services.set_asset_status(asset, "in_use")
        with self.assertRaises(services.InventoryError):
            services.set_asset_status(asset, "disposed", "")
        with self.assertRaises(services.InventoryError):
            services.set_asset_status(asset, "broken")
        self.assertEqual(services.set_asset_status(asset, "disposed", "Beyond repair").status, "disposed")
        with self.assertRaises(services.InventoryError):
            services.set_asset_status(asset, "in_use")

    def test_status_view_edit_and_scope(self):
        asset = services.create_asset(Asset(school=self.a, name="Fan"))
        other = services.create_asset(Asset(school=self.b, name="B fan"))
        self.client.force_login(self.store)
        self.client.post(reverse("inventory:asset_status", args=[asset.pk]), {"status": "repair"})
        asset.refresh_from_db()
        self.assertEqual(asset.status, "repair")
        self.assertTrue(AuditLog.objects.filter(action="ASSET_STATUS_CHANGED").exists())
        self.assertEqual(self.client.post(reverse("inventory:asset_status", args=[other.pk]),
                                          {"status": "repair"}).status_code, 404)
        resp = self.client.get(reverse("inventory:assets"), {"status": "repair"})
        self.assertEqual([a.name for a in resp.context["page"]], ["Fan"])


class PermissionAndDashboardTests(InvBase):
    def test_access_matrix(self):
        rows = [(self.teacher_a, 403, 403), (self.principal, 200, 403), (self.store, 200, 200)]
        for user, view, manage in rows:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(reverse("inventory:items")).status_code, view)
                self.assertEqual(self.client.get(reverse("inventory:assets")).status_code, view)
                self.assertEqual(self.client.get(reverse("inventory:item_create")).status_code, manage)
                self.assertEqual(self.client.get(reverse("inventory:asset_create")).status_code, manage)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("inventory:items")).status_code, 302)

    def test_dashboard_cards(self):
        self.move("in", 3)                                    # 3 <= reorder level 5: low
        asset = services.create_asset(Asset(school=self.a, name="Fan"))
        services.set_asset_status(asset, "repair")
        self.assertEqual(services.dashboard_stats(self.a), {"low": 1, "repair": 1})
        self.assertEqual(services.dashboard_stats(self.b), {"low": 0, "repair": 0})
        self.client.force_login(self.principal)
        cards = dict(self.client.get(reverse("dashboard:home")).context["cards"])
        self.assertEqual((cards["Low stock items"], cards["Assets under repair"]), (1, 1))
        self.client.force_login(self.teacher_a)
        self.assertNotIn("Low stock items", dict(self.client.get(reverse("dashboard:home")).context["cards"]))