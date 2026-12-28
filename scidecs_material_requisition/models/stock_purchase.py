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


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    matreq_line_id = fields.Many2one("matreq.line", string="Requested Item", readonly=True, copy=False, index="btree_not_null", ondelete="set null")
