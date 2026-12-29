# -*- coding: utf-8 -*-
from odoo import fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    # Not copied when somebody duplicates a transfer: only a backorder keeps serving the request.
    matreq_line_id = fields.Many2one("matreq.line", string="Requested Item", readonly=True, copy=False, index="btree_not_null", ondelete="set null")

    def _prepare_move_split_vals(self, qty):
        return dict(super()._prepare_move_split_vals(qty), matreq_line_id=self.matreq_line_id.id)

    def _prepare_merge_moves_distinct_fields(self):
        return super()._prepare_merge_moves_distinct_fields() + ["matreq_line_id"]

    def write(self, vals):
        result = super().write(vals)
        if {"quantity", "product_uom_qty"} & set(vals):
            self._matreq_corrected()
        return result

    def unlink(self):
        lines = self.sudo().matreq_line_id
        result = super().unlink()
        lines.request_id._refresh_state()
        return result

    def _matreq_corrected(self):
        """Somebody changed the quantity of a finished transfer."""
        self.sudo().filtered(lambda move: move.state == "done" and move.matreq_line_id).matreq_line_id.request_id._refresh_state()

    def _action_done(self, cancel_backorder=False):
        lines = self.sudo().matreq_line_id  # a stock user may not see the request
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        (lines | moves.exists().sudo().matreq_line_id).request_id._refresh_state()
        return moves

    def _action_cancel(self):
        lines = self.sudo().matreq_line_id  # a stock user may not see the request
        result = super()._action_cancel()
        lines.request_id._refresh_state()
        return result


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def write(self, vals):
        result = super().write(vals)
        if "quantity" in vals:
            self.move_id._matreq_corrected()
        return result


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    def action_merge(self):
        """Odoo adds up lines of one product that are due on the same day, and a request would lose what is bought for it.
        So lines bought for a request get days far apart while Odoo merges, and their own day back after that."""
        lines = self.filtered(lambda order: order.state in ("draft", "sent")).order_line.filtered(lambda line: line.sudo().matreq_line_id and line.date_planned)
        days = {line: line.date_planned for line in lines}
        for number, line in enumerate(lines, 1):
            line.date_planned = fields.Datetime.add(days[line], days=7000 + 10 * number)
        result = super().action_merge()
        for line, day in days.items():
            line.date_planned = day
        return result


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    matreq_line_id = fields.Many2one("matreq.line", string="Requested Item", readonly=True, copy=False, index="btree_not_null", ondelete="set null")

    def _find_candidate(self, *args, **kwargs):
        """Replenishment makes a line of its own instead of adding to what is bought for a request."""
        return super(PurchaseOrderLine, self.filtered(lambda line: not line.sudo().matreq_line_id))._find_candidate(*args, **kwargs)
