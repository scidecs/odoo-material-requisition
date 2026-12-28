# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import STORE, use_new_icons


class MatreqPlace(models.Model):
    _name = "matreq.place"
    _description = "Place that uses material"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one("stock.warehouse", string="Supplied by", required=True, compute="_compute_warehouse_id", store=True, readonly=False,
                                   precompute=True, domain="[('company_id', '=', company_id)]", help="The store that hands the material out.")
    location_id = fields.Many2one("stock.location", string="Goods Go to", required=True, compute="_compute_location_id", store=True, readonly=False,
                                  precompute=True, domain="[('usage', 'in', ('internal', 'production', 'customer')), ('company_id', 'in', (company_id, False))]",
                                  help="'Material Used' takes the goods out of stock when they are handed over. "
                                       "Choose a stock location instead if the place keeps its own stock that you count.")
    approver_id = fields.Many2one("res.users", string="Approver", domain=[("share", "=", False)],
                                  help="Requests wait for this person. Empty: they go straight to the store, for everyone who may ask for this place.")
    member_ids = fields.Many2many("res.users", "matreq_place_member_rel", "place_id", "user_id", string="People", domain=[("share", "=", False)],
                                  help="They see every request of this place, and it is filled in when they ask for something. "
                                       "Empty: every employee may ask for this place.")
    may_ask = fields.Boolean(compute="_compute_may_ask", search="_search_may_ask")
    request_count = fields.Integer(compute="_compute_request_count")

    @api.depends("company_id")
    def _compute_warehouse_id(self):
        for place in self:
            if not place.warehouse_id or place.warehouse_id.company_id != place.company_id:
                place.warehouse_id = self.env["stock.warehouse"].search([("company_id", "=", place.company_id.id)], limit=1)

    @api.depends("company_id")
    def _compute_location_id(self):
        for place in self:
            if not place.location_id or place.location_id.company_id not in (place.company_id, self.env["res.company"]):
                place.location_id = self._used_location(place.company_id)

    @api.depends("member_ids", "approver_id")
    @api.depends_context("uid")
    def _compute_may_ask(self):
        store = self.env.user.has_group(STORE)
        for place in self:
            place.may_ask = store or not place.member_ids or self.env.user in place.member_ids | place.approver_id

    @api.model
    def _search_may_ask(self, operator, value):
        """Only used by the choice of places on a request: ('may_ask', '=', True)."""
        if self.env.user.has_group(STORE):
            return [(1, "=", 1)]
        return ["|", "|", ("member_ids", "=", False), ("member_ids", "in", [self.env.uid]), ("approver_id", "=", self.env.uid)]

    def _compute_request_count(self):
        for place in self:
            place.request_count = self.env["matreq.request"].search_count([("place_id", "=", place.id)])

    @api.constrains("company_id", "warehouse_id", "location_id")
    def _check_company_of_store(self):
        for place in self.sudo():
            if place.warehouse_id.company_id != place.company_id or place.location_id.company_id not in (place.company_id, self.env["res.company"]):
                raise ValidationError(self.env._("The store and the location of %s must belong to its company.", place.name))
            if place.location_id == place.warehouse_id.lot_stock_id:
                raise ValidationError(self.env._("The goods of %s can't go to the location they come from.", place.name))

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view

    def write(self, vals):
        if "company_id" in vals:
            for place in self:
                if place.company_id.id != vals["company_id"] and self.env["matreq.request"].sudo().search_count([("place_id", "=", place.id)]):
                    raise UserError(self.env._("%s has requests. Make a new place for the other company.", place.name))
        return super().write(vals)

    # ------------------------------------------------------------------ stock set-up
    @api.model
    def _used_location(self, company):
        """One location for each company where handed over goods are counted as used."""
        if not company:
            return self.env["stock.location"]
        # Not an "inventory" location: from Odoo 19 that means scrap, where a transfer can't be done in part or returned.
        # Not "production" either: Manufacturing takes the first one it finds as its own.
        location = self.env["stock.location"].sudo().search([("matreq_used", "=", True), ("company_id", "=", company.id)], limit=1)
        return location or self.env["stock.location"].sudo().create({
            "name": self.env._("Material Used"), "usage": "customer", "company_id": company.id, "location_id": False, "matreq_used": True})

    def _picking_type(self):
        """The store's own kind of transfer, so that these show up as one tile in Inventory. Odoo's internal type is often switched off."""
        self.ensure_one()
        warehouse = self.warehouse_id.sudo()
        kinds = self.env["stock.picking.type"].sudo()
        kind = kinds.search([("matreq_supply", "=", True), ("warehouse_id", "=", warehouse.id)], limit=1)
        return kind or kinds.create({
            "name": self.env._("Material Requests"), "code": "internal", "sequence_code": "MR", "warehouse_id": warehouse.id, "company_id": warehouse.company_id.id,
            "default_location_src_id": warehouse.lot_stock_id.id, "default_location_dest_id": self._used_location(warehouse.company_id).id,
            "reservation_method": "at_confirm", "matreq_supply": True})

    @api.model
    def _make_first_places(self):
        """After installing, one place for each company with a store, so that the first request can be made at once."""
        for warehouse in self.env["stock.warehouse"].sudo().search([], order="company_id, sequence, id"):
            if not self.sudo().with_context(active_test=False).search_count([("company_id", "=", warehouse.company_id.id)]):
                self.sudo().create({"name": self.env._("General use"), "company_id": warehouse.company_id.id, "warehouse_id": warehouse.id})

    def action_requests(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "matreq.request", "view_mode": "list,form", "domain": [("place_id", "=", self.id)],
                "context": {"default_place_id": self.id}}


class StockLocation(models.Model):
    _inherit = "stock.location"

    matreq_used = fields.Boolean(string="Material Used", readonly=True, copy=False)


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    matreq_supply = fields.Boolean(string="For Material Requests", readonly=True, copy=False)
