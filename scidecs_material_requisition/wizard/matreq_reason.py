# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models


class MatreqReason(models.TransientModel):
    _name = "matreq.reason"
    _description = "Reason for refusing or closing"

    kind = fields.Selection([("refuse", "Refuse"), ("close", "Close")], required=True, readonly=True)
    request_id = fields.Many2one("matreq.request", readonly=True, ondelete="cascade")
    line_id = fields.Many2one("matreq.line", readonly=True, ondelete="cascade")
    reason = fields.Char(required=True)

    @api.model
    def _open(self, kind, request=None, line=None):
        return {"type": "ir.actions.act_window", "name": _("Refuse the Request") if kind == "refuse" else _("Close the Item"),
                "res_model": self._name, "view_mode": "form", "target": "new",
                "context": {"default_kind": kind, "default_request_id": request.id if request else False, "default_line_id": line.id if line else False}}

    def action_confirm(self):
        self.ensure_one()
        if self.kind == "refuse":
            self.request_id._refuse(self.reason)
        else:
            self.line_id._close(self.reason)
        return {"type": "ir.actions.act_window_close"}
