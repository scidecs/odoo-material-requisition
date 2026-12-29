# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, tagged

from .common import APP, MatreqMixin


@tagged("post_install", "-at_install")
class TestMatreqRights(MatreqMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_matreq()

    def test_who_sees_what(self):
        request = self._request((self.bolt, 1), place=self.place)
        for user, seen in ((self.asker, 1), (self.colleague, 1), (self.approver, 1), (self.keeper, 1), (self.stranger, 0)):
            self.assertEqual(self.env["matreq.request"].with_user(user).search_count([("id", "=", request.id)]), seen, user.name)
            self.assertEqual(self.env["matreq.line"].with_user(user).search_count([("request_id", "=", request.id)]), seen, user.name)
        with self.assertRaises(UserError):
            request.with_user(self.colleague).write({"priority": "1"})
        with self.assertRaises(AccessError):
            request.with_user(self.colleague).action_cancel()
        with self.assertRaises(AccessError):
            request.with_user(self.stranger).action_cancel()

    def test_staff_reads_the_form(self):
        """An employee without any Inventory or Purchase right opens a request that is being supplied."""
        self._stock(self.bolt, 1)
        request = self._request((self.bolt, 3))
        self._supply(request)
        views = self.env["matreq.request"].with_user(self.asker).get_views([(False, "form"), (False, "tree"), (False, "kanban"), (False, "search")])
        self.assertNotIn("action_pickings", views["views"]["form"]["arch"])
        names = [name for name, field in views["models"]["matreq.request"]["fields"].items()] if "fields" in views["models"]["matreq.request"] else list(views["models"]["matreq.request"])
        request.invalidate_recordset()
        request.read([name for name in names if name in request._fields])
        lines = request.line_ids.read(["product_id", "quantity", "uom_id", "in_store", "qty_issued", "stage", "expected_on", "can_edit"])
        self.assertEqual(lines[0]["in_store"], 1)
        with self.assertRaises(AccessError):
            request.line_ids.read(["move_ids"])

    def test_own_steps_cant_be_written(self):
        request = self._request((self.bolt, 1), place=self.place)
        for values in ({"state": "approved"}, {"approver_id": self.asker.id}, {"name": "X"}, {"decided_by_id": self.asker.id}):
            with self.assertRaises(AccessError):
                request.write(values)
            with self.assertRaises(AccessError):
                self.env["matreq.request"].with_user(self.asker).create(dict(values, place_id=self.place.id))
        sneaky = self.env["matreq.request"].with_user(self.asker).with_context(default_state="approved", default_name="X").create({"place_id": self.place.id})
        self.assertEqual((sneaky.state, sneaky.name != "X"), ("draft", True))
        for values in ({"qty_issued": 5}, {"closed": True}, {"stage": "done"}, {"request_id": sneaky.id}):
            with self.assertRaises(AccessError):
                request.line_ids.write(values)
        with self.assertRaises(UserError):
            self.env["matreq.line"].with_user(self.asker).create({"request_id": request.id, "product_id": self.bolt.id})

    def test_for_somebody_else(self):
        with self.assertRaises(AccessError):
            self._request((self.bolt, 1), requester_id=self.stranger.id)
        request = self._request((self.bolt, 1), user=self.keeper, requester_id=self.stranger.id)
        self.assertEqual(request.with_user(self.stranger).state, "approved")
        draft = self._request((self.bolt, 1), submit=False)
        with self.assertRaises(AccessError):
            draft.requester_id = self.stranger

    def test_supply_needs_the_store(self):
        request = self._request((self.bolt, 1))
        with self.assertRaises(AccessError):
            request.action_supply()
        with self.assertRaises(AccessError):
            request.line_ids.action_supply()
        with self.assertRaises(AccessError):
            self.env["matreq.supply"].with_user(self.asker).create({"company_id": self.company.id})
        with self.assertRaises(AccessError):
            self.env["matreq.place"].with_user(self.keeper).create({"name": "Mine"})

    def test_stock_user_without_the_app_role(self):
        """Somebody in the store who only works with transfers can still validate one."""
        clerk = self._user("clerk", "stock.group_stock_user")
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 2))
        self._supply(request)
        picking = request.sudo().line_ids.move_ids.picking_id.with_user(clerk)
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(request.state, "done")

    def test_reason_window_checks_the_right(self):
        request = self._request((self.bolt, 1), place=self.place)
        for user in (self.asker, self.stranger):
            with self.assertRaises(AccessError):
                self.env["matreq.reason"].with_user(user).create({"kind": "refuse", "request_id": request.id, "reason": "No"}).action_confirm()
        with self.assertRaises(UserError):
            self.env["matreq.reason"].with_user(self.asker).create({"kind": "close", "line_id": request.line_ids.id, "reason": "No"}).action_confirm()

    def test_two_companies(self):
        other = self.env["res.company"].create({"name": "Second Company"})
        self.env.user.company_ids |= other
        store = self.env["stock.warehouse"].sudo().search([("company_id", "=", other.id)], limit=1)
        place = self.env["matreq.place"].create({"name": "Second", "company_id": other.id})
        self.assertEqual((place.warehouse_id, place.location_id.company_id), (store, other))
        self.assertNotEqual(place.location_id, self.place.location_id)
        worker = self._user("worker", companies=other)
        boss = self._user("boss", APP + "group_matreq_store", companies=other)
        request = self._request((self.bolt, 1), user=worker, place=place)
        self.assertEqual(request.company_id, other)
        for record in (request, request.line_ids, place):
            self.assertFalse(record.with_user(self.keeper).search([("id", "=", record.id)]), record._name)
        self._supply(request, boss)
        self.assertEqual(request.sudo().line_ids.move_ids.company_id, other)
        both = self._user("both", APP + "group_matreq_store", companies=self.company | other)
        mine = self._request((self.bolt, 1))
        with self.assertRaises(UserError):
            (mine.line_ids | request.line_ids).with_user(both).with_context(allowed_company_ids=[self.company.id, other.id]).action_supply()
        with self.assertRaises(ValidationError):
            self.place.warehouse_id = store
        with self.assertRaises(UserError):
            place.write({"company_id": self.company.id, "warehouse_id": self.store.id, "location_id": self.place.location_id.id})
