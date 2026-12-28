# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, tagged

from .common import MatreqMixin


@tagged("post_install", "-at_install")
class TestMatreqRequest(MatreqMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_matreq()

    def test_first_request_without_set_up(self):
        first = self.env["matreq.place"].search([("name", "=", "General use")], limit=1)
        self.assertTrue(first, "Installing makes a place for each company with a store")
        request = self._request(("A box of gloves", 1), place=first)
        self.assertEqual(request.state, "approved", "No approver: straight to the store")
        self.assertTrue(request.name.startswith("MR/"))
        self.assertEqual(request.line_ids.uom_id, self.unit)

    def test_place_is_filled_in(self):
        request = self.env["matreq.request"].with_user(self.asker).new({})
        self.assertEqual(request.place_id, self.place)
        self._request((self.bolt, 1), user=self.stranger)
        self.assertEqual(self.env["matreq.request"].with_user(self.stranger).default_get(["place_id"])["place_id"], self.free_place.id, "The last one used")

    def test_approve(self):
        request = self._request((self.bolt, 5), place=self.place)
        self.assertEqual((request.state, request.approver_id), ("submitted", self.approver))
        self.assertEqual(request.sudo().activity_ids.user_id, self.approver)
        for user in (self.asker, self.colleague, self.keeper):
            with self.assertRaises(AccessError):
                request.with_user(user).action_approve()
        mine = request.with_user(self.approver)
        self.assertTrue(mine.can_approve)
        mine.line_ids.quantity = 3
        self.assertIn("5 Units is now Bolt, 3 Units", " ".join(request.sudo().message_ids.mapped("body")).replace("&nbsp;", " "))
        with self.assertRaises(UserError):
            mine.line_ids.product_id = self.paint
        mine.action_approve()
        self.assertEqual((request.state, request.decided_by_id), ("approved", self.approver))
        self.assertFalse(request.sudo().activity_ids)
        self.assertIn(self.asker.partner_id, request.sudo().message_ids.partner_ids | request.sudo().message_ids.notified_partner_ids)
        with self.assertRaises(UserError):
            mine.action_approve()

    def test_refuse_and_send_again(self):
        request = self._request((self.bolt, 5), place=self.place)
        action = request.with_user(self.approver).action_refuse()
        window = self.env["matreq.reason"].with_user(self.approver).with_context(**action["context"]).create({"reason": "Use the old ones"})
        window.action_confirm()
        self.assertEqual((request.state, request.refuse_reason), ("refused", "Use the old ones"))
        request.action_draft()
        request.line_ids.quantity = 2
        request.action_submit()
        self.assertEqual((request.state, request.refuse_reason), ("submitted", False))

    def test_manager_stands_in_but_not_for_own(self):
        request = self._request((self.bolt, 1), place=self.place)
        request.with_user(self.manager).action_approve()
        own = self._request((self.bolt, 1), place=self.place, user=self.manager)
        with self.assertRaises(AccessError):
            own.action_approve()
        self.assertEqual(self._request((self.bolt, 1), place=self.place, user=self.approver).state, "approved", "The approver needs no second approver")

    def test_bad_input(self):
        with self.assertRaises(UserError):
            self._request()
        for item in ((self.bolt, 0), (self.bolt, -1), ("  ", 1)):
            with self.assertRaises(ValidationError):
                self._request(item, submit=False)
        with self.assertRaises(ValidationError):
            self._request((self.env["product.product"].create({"name": "Cleaning", "type": "service"}), 1), submit=False)
        with self.assertRaises(ValidationError):
            self.env["matreq.request"].with_user(self.asker).create({"place_id": self.free_place.id, "line_ids": [
                Command.create({"product_id": self.bolt.id, "uom_id": self.env.ref("uom.product_uom_kgm").id})]})

    def test_unit_follows_product(self):
        request = self._request((self.bolt, 1), submit=False)
        request.line_ids.uom_id = self.dozen
        self.paint.uom_id = self.env.ref("uom.product_uom_litre")
        request.line_ids.product_id = self.paint
        self.assertEqual(request.line_ids.uom_id, self.paint.uom_id)

    def test_nothing_changes_after_sending(self):
        request = self._request((self.bolt, 1), place=self.place)
        for change in ({"reason": "Other"}, {"place_id": self.free_place.id}, {"line_ids": [Command.create({"product_id": self.paint.id})]},
                       {"line_ids": [Command.update(request.line_ids.id, {"quantity": 50})]}, {"line_ids": [Command.delete(request.line_ids.id)]}):
            with self.assertRaises(UserError):
                request.write(change)
        with self.assertRaises(UserError):
            request.unlink()
        copy = request.copy()
        self.assertEqual((copy.state, copy.line_ids.quantity, copy.asked_on), ("draft", 1, False))
        copy.unlink()

    def test_cancel(self):
        request = self._request((self.bolt, 1), place=self.place)
        request.action_cancel()
        self.assertEqual(request.state, "cancelled")
        self.assertFalse(request.sudo().activity_ids)
        request.action_draft()
        self.assertEqual(request.state, "draft")

    def test_place_checks(self):
        with self.assertRaises(ValidationError):
            self.place.location_id = self.store.lot_stock_id
        self.assertEqual(self.place.location_id.usage, "inventory")
        self.assertEqual(self.place._picking_type(), self.free_place._picking_type(), "One kind of transfer for each store")
