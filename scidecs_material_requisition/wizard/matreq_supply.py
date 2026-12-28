# -*- coding: utf-8 -*-
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.compat import QTY_DIGITS, is_stocked, move_uom_field, purchase_uom_field

BUYER = "purchase.group_purchase_user"


class MatreqSupply(models.TransientModel):
    _name = "matreq.supply"
    _description = "Supply requested items"

    company_id = fields.Many2one("res.company", required=True, readonly=True)
    line_ids = fields.One2many("matreq.supply.line", "supply_id", string="Items")
    can_buy = fields.Boolean(readonly=True)
    missing = fields.Boolean(compute="_compute_missing")

    @api.depends("line_ids.missing")
    def _compute_missing(self):
        for supply in self:
            supply.missing = any(line.missing for line in supply.line_ids)

    @api.model
    def _open(self, lines):
        lines = lines.filtered(lambda line: not line.closed and not line._covered(line.qty_issued))
        if not lines:
            raise UserError(self.env._("Nothing is left to supply here."))
        unnamed = lines.filtered(lambda line: not line.product_id)
        if unnamed:
            raise UserError(self.env._("Choose the product for these items first: %s", ", ".join(unnamed.mapped("description"))))
        if len(lines.company_id) > 1:
            raise UserError(self.env._("Supply the requests of one company at a time."))
        can_buy = self.env.user.has_group(BUYER)
        supply = self.create({"company_id": lines.company_id.id, "can_buy": can_buy, "line_ids": [
            (0, 0, values) for values in self._plan(lines.sorted(lambda line: (line.priority != "1", line.date_needed, line.id)), can_buy)]})
        return {"type": "ir.actions.act_window", "name": self.env._("Supply"), "res_model": self._name, "res_id": supply.id, "view_mode": "form", "target": "new", "context": {"dialog_size": "extra-large"}}

    @api.model
    def _plan(self, lines, can_buy):
        """What the store has goes to the most urgent item first. The rest is missing, unless it is already being bought."""
        given = defaultdict(float)  # (store, product): free stock already planned for another item in this window, in the product's unit
        plan = []
        for line in lines:
            product = line.product_id
            left = line.quantity - line.qty_issued - line.qty_reserved
            key = (line.place_id.warehouse_id.id, product.id)
            if is_stocked(product):
                free = max(line._free() - product.uom_id._compute_quantity(given[key], line.uom_id, round=False), 0.0)
                take = min(max(left, 0.0), free)
                given[key] += line.uom_id._compute_quantity(take, product.uom_id, round=False)
            else:
                take = free = max(left, 0.0)
            missing = max(left - take - line.qty_incoming, 0.0)
            missing = missing if line._compare(missing, 0) > 0 else 0.0
            plan.append({"line_id": line.id, "need": line.quantity - line.qty_issued, "in_store": free + line.qty_reserved, "on_the_way": line.qty_incoming, "missing": missing,
                         "buy": missing if can_buy else 0.0, "vendor_id": self._vendor(line).id, "seen": self._seen(line)})
        return plan

    @api.model
    def _seen(self, line):
        """What was already done for the item when the window was opened."""
        return "%.4f/%.4f/%.4f" % (line.qty_issued, line.qty_moving, line.qty_bought)

    @api.model
    def _vendor(self, line):
        """The first vendor on the product. The buyer may choose another one."""
        return line.product_id.with_company(line.company_id)._prepare_sellers()[:1].partner_id

    # ------------------------------------------------------------------ confirm
    def action_confirm(self):
        self.ensure_one()
        lines = self.line_ids.line_id
        # Two people pressing at once: the second one waits here and then sees what the first one did.
        self.env.cr.execute("SELECT id FROM matreq_line WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(lines.ids)])
        lines.invalidate_recordset()
        lines._need_store()
        if lines.company_id != self.company_id or not all(line.product_id for line in lines):
            raise UserError(self.env._("Open Supply again from the request."))
        if any(rec.line_id.closed or rec.seen != self._seen(rec.line_id) for rec in self.line_ids):
            raise UserError(self.env._("Somebody worked on these items in the meantime. Open Supply again to see what is left."))
        orders = self._buy(self.line_ids.filtered(lambda rec: rec.buy > 0))
        pickings = self.env["stock.picking"]
        for request in lines.request_id:
            pickings |= self._transfer(request, lines & request.line_ids)
        if not orders and not pickings:
            raise UserError(self.env._("Everything here is already on a transfer or being bought."))
        lines.request_id._refresh_state()
        for request in lines.request_id:
            made = [doc.name for doc in (request.line_ids & lines).move_ids.picking_id & pickings]
            made += [order.name for order in orders if order.order_line.matreq_line_id & request.line_ids]
            if made:
                request.message_post(body=self.env._("Supplied with %s.", ", ".join(made)), subtype_xmlid="mail.mt_note")
        return self._show(pickings, orders)

    def _show(self, pickings, orders):
        if len(pickings) == 1 and not orders:
            return {"type": "ir.actions.act_window", "res_model": "stock.picking", "res_id": pickings.id, "view_mode": "form", "views": [(False, "form")]}
        if len(orders) == 1 and not pickings:
            return {"type": "ir.actions.act_window", "res_model": "purchase.order", "res_id": orders.id, "view_mode": "form", "views": [(False, "form")]}
        return {"type": "ir.actions.act_window_close"}

    def _transfer(self, request, lines):
        """One transfer for everything the request still needs. Odoo reserves what is there, and the rest when it arrives."""
        env, unit = self.env, move_uom_field(self.env)
        place = request.place_id.sudo()
        todo = [(line, line.quantity - line.qty_issued - line.qty_moving) for line in lines]
        todo = [(line, qty) for line, qty in todo if line._compare(qty, 0) > 0]
        if not todo:
            return env["stock.picking"]
        kind = place._picking_type()
        source, target = place.warehouse_id.lot_stock_id, place.location_id
        when = fields.Datetime.to_datetime(max(request.date_needed, fields.Date.context_today(self)))
        moves = []
        for line, qty in todo:
            # In the product's own unit where that is exact: a dozen handed over in three parts of 4 pieces is a dozen, not 0.99.
            own = line.uom_id._compute_quantity(qty, line.product_id.uom_id, rounding_method="HALF-UP")
            exact = line._compare(line.product_id.uom_id._compute_quantity(own, line.uom_id, round=False), qty) == 0
            qty, uom = (own, line.product_id.uom_id) if exact else (qty, line.uom_id)
            values = {"product_id": line.product_id.id, "product_uom_qty": qty, unit: uom.id, "location_id": source.id, "location_dest_id": target.id,
                      "company_id": request.company_id.id, "origin": request.name, "date": when, "matreq_line_id": line.id}
            if "name" in env["stock.move"]._fields:
                values["name"] = line.product_id.display_name
            moves.append((0, 0, values))
        picking = env["stock.picking"].with_company(request.company_id).create({
            "picking_type_id": kind.id, "location_id": source.id, "location_dest_id": target.id, "origin": request.name, "company_id": request.company_id.id,
            "scheduled_date": when, "priority": request.priority, "move_ids": moves})
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _buy(self, wanted):
        """One request for quotation for each vendor, as a draft for the buyer."""
        orders = self.env["purchase.order"]
        if not wanted:
            return orders
        if not self.env.user.has_group(BUYER):
            raise AccessError(self.env._("Buying needs Odoo's Purchase rights. Supply what the store has, and ask a buyer to open this request."))
        if wanted.filtered(lambda rec: not rec.vendor_id):
            raise UserError(self.env._("Choose a vendor for: %s", ", ".join(wanted.filtered(lambda rec: not rec.vendor_id).mapped("line_id.display_name"))))
        unit = purchase_uom_field(self.env)
        groups = defaultdict(lambda: self.env["matreq.supply.line"])
        for rec in wanted:
            groups[rec.vendor_id, rec.line_id.place_id.warehouse_id] |= rec
        for (vendor, warehouse), items in groups.items():
            # First the vendor, so that Odoo fills in terms, taxes, currency and buyer. Then the items.
            order = orders.with_company(self.company_id).create({
                "partner_id": vendor.id, "company_id": self.company_id.id, "picking_type_id": warehouse.in_type_id.id,
                "origin": ", ".join(sorted(set(items.line_id.request_id.mapped("name"))))})
            order.onchange_partner_id()
            order.write({"order_line": [(0, 0, {"product_id": rec.line_id.product_id.id, "product_qty": rec.buy, unit: rec.line_id.uom_id.id, "matreq_line_id": rec.line_id.id}) for rec in items]})
            orders |= order
        return orders


class MatreqSupplyLine(models.TransientModel):
    _name = "matreq.supply.line"
    _description = "Item to supply"

    supply_id = fields.Many2one("matreq.supply", required=True, ondelete="cascade")
    can_buy = fields.Boolean(related="supply_id.can_buy")
    line_id = fields.Many2one("matreq.line", string="Item", required=True, readonly=True, ondelete="cascade")
    request_id = fields.Many2one(related="line_id.request_id", related_sudo=False)
    uom_id = fields.Many2one(related="line_id.uom_id", related_sudo=False)
    need = fields.Float(digits=QTY_DIGITS, readonly=True, string="Needed")
    in_store = fields.Float(digits=QTY_DIGITS, readonly=True)
    on_the_way = fields.Float(digits=QTY_DIGITS, readonly=True)
    missing = fields.Float(digits=QTY_DIGITS, readonly=True)
    seen = fields.Char(readonly=True)
    buy = fields.Float(digits=QTY_DIGITS, help="Goes on a request for quotation. Type more to fill up the store.")
    vendor_id = fields.Many2one("res.partner", string="Vendor", domain="[('company_id', 'in', (False, parent.company_id))]")
