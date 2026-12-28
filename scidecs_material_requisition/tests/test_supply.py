# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import Form, TransactionCase, tagged

from ..models.compat import ODOO_MAJOR
from .common import MatreqMixin


@tagged("post_install", "-at_install")
class TestMatreqSupply(MatreqMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_matreq()

    def _left(self, product):
        return product.with_context(location=self.store.lot_stock_id.id).qty_available

    def test_all_in_store(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 4))
        self.assertEqual((request.line_ids.stage, request.line_ids.in_store), ("todo", 10))
        window = self._supply(request, self.keeper)
        self.assertEqual((window.line_ids.missing, window.missing), (0, False))
        picking = request.sudo().line_ids.move_ids.picking_id
        self.assertEqual((picking.state, picking.origin, request.state, request.line_ids.stage), ("assigned", request.name, "supply", "ready"))
        self.assertEqual(request.line_ids.in_store, 10, "What is set aside for this item still counts for it")
        self._hand_over(picking)
        self.assertEqual((request.state, request.line_ids.stage, request.line_ids.qty_issued, self._left(self.bolt)), ("done", "done", 4, 6))
        self.assertIn(self.asker.partner_id, request.sudo().message_ids.notified_partner_ids | request.sudo().message_ids.partner_ids)
        self.assertEqual((request.sudo().picking_count, request.sudo().purchase_count), (1, 0))

    def test_buys_only_what_is_missing(self):
        self._stock(self.bolt, 3)
        request = self._request((self.bolt, 10), (self.paint, 2))
        window = self._open(request, self.buyer)
        self.assertEqual([(line.need, line.in_store, line.missing, line.buy, line.vendor_id) for line in window.line_ids],
                         [(10, 3, 7, 7, self.vendor), (2, 0, 2, 2, self.vendor2)])
        window.action_confirm()
        orders = request.sudo().line_ids.purchase_line_ids.order_id
        self.assertEqual({(order.partner_id, order.state, order.order_line.product_qty) for order in orders}, {(self.vendor, "draft", 7), (self.vendor2, "draft", 2)})
        bolts, paint = request.line_ids
        self.assertEqual((bolts.stage, paint.stage, bolts.qty_reserved), ("rfq", "rfq", 3))
        order = orders.filtered(lambda rec: rec.partner_id == self.vendor)
        order.button_confirm()
        self.assertEqual(bolts.stage, "order")
        self.assertTrue(bolts.expected_on)
        self._receive(order)
        self.assertEqual((bolts.stage, bolts.qty_reserved, bolts.qty_incoming), ("ready", 10, 0), "Odoo sets the new goods aside for the waiting transfer")
        self._hand_over(request.sudo().line_ids.move_ids.picking_id.filtered(lambda rec: rec.state != "done"))
        self.assertEqual((bolts.stage, paint.stage, request.state), ("done", "rfq", "supply"))
        self._receive(orders - order)
        self._hand_over(request.sudo().line_ids.move_ids.picking_id.filtered(lambda rec: rec.state != "done"))
        self.assertEqual((paint.stage, request.state), ("done", "done"))

    def test_pressing_twice_does_nothing_twice(self):
        self._stock(self.bolt, 3)
        request = self._request((self.bolt, 10))
        first, second = self._open(request, self.buyer), self._open(request, self.buyer)
        first.action_confirm()
        again = self._open(request, self.buyer)
        self.assertEqual((again.line_ids.missing, again.line_ids.on_the_way), (0, 7))
        with self.assertRaises(UserError):
            again.action_confirm()
        with self.assertRaises(UserError):
            second.action_confirm()
        self.assertEqual((len(request.sudo().line_ids.move_ids), request.line_ids.qty_bought), (1, 7))

    def test_buy_later_by_a_buyer(self):
        self._stock(self.bolt, 1)
        request = self._request((self.bolt, 5))
        window = self._open(request, self.keeper)
        self.assertEqual((window.can_buy, window.missing, window.line_ids.buy), (False, True, 0))
        window.action_confirm()
        self.assertEqual((request.line_ids.qty_bought, request.line_ids.qty_moving), (0, 5))
        window = self._open(request, self.buyer)
        self.assertEqual((window.line_ids.missing, window.line_ids.buy), (4, 4))
        window.action_confirm()
        self.assertEqual((request.line_ids.qty_bought, request.line_ids.qty_moving), (4, 5))
        cheat = self._open(self._request((self.bolt, 5)), self.keeper)
        cheat.line_ids.write({"buy": 5, "vendor_id": self.vendor.id})
        with self.assertRaises(AccessError):
            cheat.action_confirm()

    def test_cancelled_purchase_is_missing_again(self):
        request = self._request((self.bolt, 5))
        self._supply(request)
        request.sudo().line_ids.purchase_line_ids.order_id.button_cancel()
        self.assertEqual((request.line_ids.qty_bought, request.line_ids.stage), (0, "wait"))
        self.assertEqual(self._open(request, self.buyer).line_ids.missing, 5)

    def test_several_requests_share_the_stock(self):
        self._stock(self.bolt, 6)
        normal = self._request((self.bolt, 5))
        urgent = self._request((self.bolt, 4), user=self.stranger, priority="1")
        window = self._open((normal | urgent).with_user(self.buyer).line_ids, self.buyer)
        self.assertEqual([(line.request_id.name, line.missing) for line in window.line_ids], [(urgent.name, 0), (normal.name, 3)], "The urgent one first")
        window.action_confirm()
        order = (normal | urgent).sudo().line_ids.purchase_line_ids.order_id
        self.assertEqual((len(order), order.origin), (1, normal.name))
        pickings = (normal | urgent).sudo().line_ids.move_ids.picking_id
        self.assertEqual(len(pickings), 2, "One transfer for each request")

    def test_same_product_twice(self):
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 4), (self.bolt, 4))
        window = self._supply(request)
        self.assertEqual(window.line_ids.mapped("missing"), [0, 3])
        self.assertEqual(request.line_ids.mapped("qty_moving"), [4, 4], "Each item keeps its own stock move")

    def test_partly_handed_over(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 6))
        self._supply(request)
        self._hand_over(request.sudo().line_ids.move_ids.picking_id, qty=2)
        line = request.line_ids
        self.assertEqual((line.qty_issued, line.qty_moving, line.qty_issued + line.qty_reserved, request.state), (2, 4, 6, "supply"), "The backorder still serves the request")
        backorder = request.sudo().line_ids.move_ids.picking_id.filtered(lambda rec: rec.state != "done")
        self._hand_over(backorder)
        self.assertEqual((line.stage, request.state), ("done", "done"))

    def test_no_backorder_puts_it_back_to_the_store(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 6))
        self._supply(request)
        self._hand_over(request.sudo().line_ids.move_ids.picking_id, qty=2, backorder=False)
        self.assertEqual((request.line_ids.stage, request.line_ids.qty_moving, request.state), ("part", 0, "approved"))
        self.assertEqual(self._open(request, self.keeper).line_ids.need, 4)
        self._supply(request, self.keeper)
        self.assertEqual(request.line_ids.qty_moving, 4)

    def test_cancelled_transfer(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 6))
        self._supply(request)
        request.sudo().line_ids.move_ids.picking_id.with_user(self.keeper).action_cancel()
        self.assertEqual((request.state, request.line_ids.stage), ("approved", "todo"))

    def test_other_unit(self):
        self._stock(self.bolt, 30)
        request = self._request((self.bolt, 1), submit=False)
        request.line_ids.write({"uom_id": self.dozen.id, "quantity": 3})
        request.action_submit()
        self.assertEqual(request.line_ids.in_store, 2.5)
        self._supply(request)
        self.assertEqual((request.line_ids.qty_reserved, request.line_ids.qty_bought), (2.5, 0.5))

    def test_free_text_needs_a_product(self):
        self._stock(self.bolt, 10)
        request = self._request(("Those round things", 2))
        with self.assertRaises(UserError):
            request.with_user(self.keeper).action_supply()
        with self.assertRaises(UserError):
            request.line_ids.product_id = self.bolt
        request.with_user(self.keeper).line_ids.product_id = self.bolt
        self.assertEqual(request.line_ids.description, "Those round things")
        self._supply(request)
        with self.assertRaises(UserError):
            request.with_user(self.keeper).line_ids.product_id = self.paint

    def test_product_that_is_not_counted(self):
        tape = self.env["product.product"].create({"name": "Tape", "type": "consu"})
        request = self._request((tape, 2))
        window = self._supply(request)
        self.assertEqual(window.line_ids.missing, 0)
        self._hand_over(request.sudo().line_ids.move_ids.picking_id)
        self.assertEqual(request.state, "done")

    def test_close_and_reopen(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 2), (self.paint, 2))
        self._supply(request)
        bolts, paint = request.line_ids
        self._hand_over(bolts.sudo().move_ids.picking_id, qty=None)
        with self.assertRaises(AccessError):
            paint.action_close()
        paint = paint.with_user(self.keeper)
        action = paint.action_close()
        self.env["matreq.reason"].with_user(self.keeper).with_context(**action["context"]).create({"reason": "Not made any more"}).action_confirm()
        self.assertEqual((paint.stage, paint.close_reason, request.state), ("closed", "Not made any more", "done"))
        self.assertIn("Still being bought", " ".join(request.sudo().message_ids.mapped("body")))
        paint.action_reopen()
        self.assertEqual((paint.stage, request.state), ("rfq", "approved"))

    def test_cancel_while_supplying(self):
        self._stock(self.bolt, 10)
        request = self._request((self.bolt, 2))
        self._supply(request)
        with self.assertRaises(UserError):
            request.action_cancel()
        request.with_user(self.keeper).action_cancel()
        self.assertEqual((request.state, set(request.sudo().line_ids.move_ids.mapped("state"))), ("cancelled", {"cancel"}))
        with self.assertRaises(UserError):
            request.action_draft()

    def test_return_does_not_reopen(self):
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 5))
        self._supply(request)
        picking = request.sudo().line_ids.move_ids.picking_id
        self._hand_over(picking)
        out = picking.move_ids
        back = self.env["stock.picking"].create({"picking_type_id": picking.picking_type_id.id, "location_id": out.location_dest_id.id, "location_dest_id": out.location_id.id, "move_ids": [
            Command.create(dict({"product_id": self.bolt.id, "product_uom_qty": 2, "location_id": out.location_dest_id.id, "location_dest_id": out.location_id.id, "origin_returned_move_id": out.id},
                                **({"name": "Back"} if "name" in out._fields else {})))]})
        back.action_confirm()
        back.move_ids.write({"quantity": 2, "picked": True})
        back.button_validate()
        self.assertEqual((back.state, self._left(self.bolt), request.state, request.line_ids.qty_issued), ("done", 2, "done", 5))

    def test_duplicated_documents_do_not_count(self):
        self._stock(self.bolt, 2)
        request = self._request((self.bolt, 5))
        self._supply(request)
        request.sudo().line_ids.move_ids.picking_id.copy()
        request.sudo().line_ids.purchase_line_ids.order_id.copy()
        self.assertEqual((request.line_ids.qty_moving, request.line_ids.qty_bought), (5, 3))

    def test_vendor_is_asked_for(self):
        glue = self._product("Glue")
        window = self._open(self._request((glue, 1)), self.buyer)
        self.assertFalse(window.line_ids.vendor_id)
        with self.assertRaises(UserError):
            window.action_confirm()
        window.line_ids.write({"vendor_id": self.vendor.id, "buy": 12})
        window.action_confirm()
        self.assertEqual(self.env["purchase.order.line"].search([("product_id", "=", glue.id)]).product_qty, 12)

    def test_place_with_own_stock(self):
        van = self.env["stock.location"].create({"name": "Van", "usage": "internal", "location_id": self.store.view_location_id.id, "company_id": self.company.id})
        self.free_place.location_id = van
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 5))
        self._supply(request)
        self._hand_over(request.sudo().line_ids.move_ids.picking_id)
        self.assertEqual(self.bolt.with_context(location=van.id).qty_available, 5)
        self.assertEqual(self._request((self.bolt, 1)).line_ids.in_store, 0, "What the van has is not in the store")

    def test_whole_form_after_supply(self):
        """Saving the form as the browser does it, by the store."""
        request = self._request((self.bolt, 1))
        request.with_user(self.keeper).write({"date_needed": self._day(3), "priority": "1", "line_ids": [Command.update(request.line_ids.id, {"quantity": 2})]})
        self.assertEqual((request.line_ids.quantity, request.priority), (2, "1"))

    def test_only_what_was_picked_leaves(self):
        """Two items set aside, one ticked: the other one stays on a backorder."""
        self._stock(self.bolt, 5)
        self._stock(self.paint, 5)
        request = self._request((self.bolt, 2), (self.paint, 2))
        self._supply(request)
        picking = request.sudo().line_ids.move_ids.picking_id.with_user(self.keeper)
        picking.move_ids.filtered(lambda move: move.product_id == self.bolt).picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual((request.line_ids.mapped("stage"), request.state, self._left(self.paint)), (["done", "ready"], "supply", 5))

    if ODOO_MAJOR < 20:  # 20 has no return window
        def test_return_window(self):
            self._stock(self.bolt, 5)
            request = self._request((self.bolt, 5))
            self._supply(request)
            picking = request.sudo().line_ids.move_ids.picking_id
            self._hand_over(picking)
            with Form(self.env["stock.return.picking"].with_context(active_id=picking.id, active_ids=picking.ids, active_model="stock.picking")) as form:
                with form.product_return_moves.edit(0) as line:
                    line.quantity = 2
            window = form.save() if form.id is None else form.record if hasattr(form, "record") else self.env["stock.return.picking"].browse(form.id)
            self.assertEqual(window.product_return_moves.mapped("quantity"), [2], "Odoo offers the goods for return")

    def test_receipt_in_two_steps_is_not_bought_twice(self):
        self.store.reception_steps = "two_steps"
        request = self._request((self.bolt, 10))
        self._supply(request)
        order = request.sudo().line_ids.purchase_line_ids.order_id
        self._receive(order)
        line = request.line_ids
        self.assertEqual((line.qty_incoming, line.stage), (10, "order"), "Received, but not on the shelves yet")
        self.assertEqual(self._open(request, self.buyer).line_ids.missing, 0)
        away = order.order_line.move_ids.move_dest_ids
        self.assertTrue(away)
        away.picking_id.action_assign()
        away.write({"quantity": 10, "picked": True})
        away.picking_id.button_validate()
        self.assertEqual((line.qty_incoming, line.qty_reserved, line.stage), (0, 10, "ready"))

    def test_vendor_delivers_less(self):
        request = self._request((self.bolt, 10))
        self._supply(request)
        order = request.sudo().line_ids.purchase_line_ids.order_id
        order.button_confirm()
        order.order_line.move_ids.write({"quantity": 6, "picked": True})
        order.picking_ids.with_context(skip_backorder=True, picking_ids_not_to_backorder=order.picking_ids.ids).button_validate()
        line = request.line_ids
        self.assertEqual((line.qty_reserved, line.qty_incoming, line.expected_on, line.stage), (6, 0, False, "wait"))
        self.assertEqual(self._open(request, self.buyer).line_ids.missing, 4)

    if ODOO_MAJOR >= 20:  # the Return button makes the transfer at once
        def test_return_button(self):
            self._stock(self.bolt, 5)
            request = self._request((self.bolt, 5))
            self._supply(request)
            picking = request.sudo().line_ids.move_ids.picking_id
            self._hand_over(picking)
            back = self.env["stock.picking"].browse(picking.action_return()["res_id"])
            back.action_return_all()
            back.move_ids.picked = True
            back.button_validate()
            self.assertEqual((back.state, self._left(self.bolt), request.state, request.line_ids.qty_issued), ("done", 5, "done", 5))

    if ODOO_MAJOR >= 18:  # 17 can't merge quotations
        def test_merged_quotations_keep_the_link(self):
            first, second = self._request((self.bolt, 3)), self._request((self.bolt, 4), (self.bolt, 5))
            self._supply(first)
            self._supply(second)
            orders = (first | second).sudo().line_ids.purchase_line_ids.order_id
            self.assertEqual(len(orders), 2)
            days = {line.matreq_line_id: line.date_planned for line in orders.order_line}
            orders.with_user(self.buyer).action_merge()
            self.assertEqual((first | second).line_ids.mapped("qty_bought"), [3, 4, 5])
            kept = (first | second).sudo().line_ids.purchase_line_ids
            self.assertEqual((len(kept.order_id), {line.matreq_line_id: line.date_planned for line in kept}), (1, days))

    def test_order_gets_the_terms_of_the_vendor(self):
        self.vendor.write({"property_supplier_payment_term_id": self.env.ref("account.account_payment_term_30days").id, "buyer_id": self.keeper.id})
        request = self._request((self.bolt, 1))
        self._supply(request)
        order = request.sudo().line_ids.purchase_line_ids.order_id
        self.assertEqual((order.payment_term_id, order.user_id, order.order_line.price_unit), (self.vendor.property_supplier_payment_term_id, self.keeper, 2))

    def test_corrected_transfer(self):
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 5))
        self._supply(request)
        picking = request.sudo().line_ids.move_ids.picking_id
        self._hand_over(picking)
        self.assertEqual(request.state, "done")
        picking.move_ids.move_line_ids.quantity = 2
        self.assertEqual((request.line_ids.qty_issued, request.line_ids.stage, request.state), (2, "part", "approved"))

    def test_move_deleted(self):
        self._stock(self.bolt, 5)
        request = self._request((self.bolt, 5))
        self._supply(request)
        move = request.sudo().line_ids.move_ids
        move._do_unreserve()
        move.state = "draft"
        move.unlink()
        self.assertEqual((request.state, request.line_ids.stage), ("approved", "todo"))

    def test_three_thirds_are_one(self):
        self._stock(self.bolt, 20)
        request = self._request((self.bolt, 1), submit=False)
        request.line_ids.uom_id = self.dozen
        request.action_submit()
        self._supply(request)
        for _part in range(3):
            picking = request.sudo().line_ids.move_ids.picking_id.filtered(lambda rec: rec.state != "done")
            move = picking.move_ids
            move.move_line_ids.unlink()
            move.write({"move_line_ids": [Command.create({"product_id": self.bolt.id, "quantity": 4, "picked": True, "location_id": move.location_id.id, "location_dest_id": move.location_dest_id.id,
                                                           "picking_id": picking.id, ("product_uom_id" if "product_uom_id" in self.env["stock.move.line"]._fields else "uom_id"): self.unit.id})]})
            picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual((self._left(self.bolt), request.line_ids.stage, request.state), (8, "done", "done"))

    def test_closed_item_opens_again_with_the_draft(self):
        request = self._request((self.bolt, 1), (self.paint, 1))
        request.line_ids[1].with_user(self.keeper)._close("Not now")
        request.action_cancel()
        request.action_draft()
        self.assertEqual(request.line_ids.mapped("closed"), [False, False])
