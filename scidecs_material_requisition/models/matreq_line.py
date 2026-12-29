# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

from .compat import QTY_DIGITS, STORE, check_access, move_uom_field, purchase_uom_field, refuse_values, same_kind_of_unit, without_defaults
from .matreq_request import OPEN

OWN_STEPS = {"closed", "close_reason", "move_ids", "purchase_line_ids"}


class MatreqLine(models.Model):
    _name = "matreq.line"
    _description = "Requested Item"
    _order = "request_id desc, sequence, id"

    sequence = fields.Integer(default=10)
    request_id = fields.Many2one("matreq.request", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="request_id.company_id", store=True, index=True)
    state = fields.Selection(related="request_id.state", store=True, string="Request Status")
    place_id = fields.Many2one(related="request_id.place_id", store=True)
    requester_id = fields.Many2one(related="request_id.requester_id", store=True)
    date_needed = fields.Date(related="request_id.date_needed", store=True)
    priority = fields.Selection(related="request_id.priority", store=True)
    can_edit = fields.Boolean(compute="_compute_can")
    can_supply = fields.Boolean(compute="_compute_can")
    can_approve = fields.Boolean(compute="_compute_can")
    product_id = fields.Many2one("product.product", string="Product", index=True, domain=[("type", "!=", "service")], ondelete="restrict")
    description = fields.Char(help="In your own words, if you don't find the product. The store picks it for you.")
    quantity = fields.Float(digits=QTY_DIGITS, default=1.0, required=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", required=True, compute="_compute_uom_id", store=True, readonly=False, precompute=True, ondelete="restrict")
    move_ids = fields.One2many("stock.move", "matreq_line_id", string="Stock Moves", groups="stock.group_stock_user")
    purchase_line_ids = fields.One2many("purchase.order.line", "matreq_line_id", string="Purchase Lines", groups="purchase.group_purchase_user")
    in_store = fields.Float(compute="_compute_in_store", compute_sudo=True, digits=QTY_DIGITS, string="In Store",
                            help="Free in the store of this place now, and what is already set aside for this item.")
    qty_issued = fields.Float(compute="_compute_moves", store=True, digits=QTY_DIGITS, string="Handed Over")
    qty_moving = fields.Float(compute="_compute_moves", store=True, digits=QTY_DIGITS, string="On a Transfer")
    qty_reserved = fields.Float(compute="_compute_moves", store=True, digits=QTY_DIGITS, string="Set Aside")
    qty_bought = fields.Float(compute="_compute_purchases", store=True, digits=QTY_DIGITS, string="Bought")
    qty_incoming = fields.Float(compute="_compute_purchases", store=True, digits=QTY_DIGITS, string="On the Way")
    expected_on = fields.Date(compute="_compute_purchases", store=True, string="Expected")
    closed = fields.Boolean(readonly=True, copy=False)
    close_reason = fields.Char(readonly=True, copy=False)
    stage = fields.Selection([("new", "Not sent yet"), ("todo", "With the store"), ("wait", "Waiting for stock"), ("rfq", "Asking for prices"), ("order", "On order"),
                              ("ready", "Ready to collect"), ("part", "Partly handed over"), ("done", "Handed over"), ("closed", "Not supplied")],
                             compute="_compute_stage", store=True, string="Where Is It")

    # ------------------------------------------------------------------ computed
    @api.depends("product_id", "description")
    def _compute_display_name(self):
        for line in self:
            line.display_name = line.product_id.display_name or line.description or ""

    @api.depends("request_id.state", "request_id.approver_id", "request_id.requester_id")
    @api.depends_context("uid")
    def _compute_can(self):
        for line in self:
            for name in ("can_edit", "can_supply", "can_approve"):
                line[name] = line.request_id[name]

    @api.depends("product_id")
    def _compute_uom_id(self):
        unit = self.env.ref("uom.product_uom_unit", raise_if_not_found=False)
        for line in self:
            # On a saved item the unit stays if it fits: "2 dozen" in plain words are still 2 dozen after the store picked the product.
            if line.product_id and not (line.uom_id and line._origin.uom_id and same_kind_of_unit(line.uom_id, line.product_id.uom_id)):
                line.uom_id = line.product_id.uom_id
            elif not line.uom_id:
                line.uom_id = unit

    @api.depends("product_id", "uom_id", "place_id", "qty_reserved", "request_id.place_id")
    def _compute_in_store(self):
        for line in self:
            line.in_store = line._free() + line.qty_reserved if line.product_id else 0.0

    def _free(self):
        """What nobody has set aside yet, in the unit of this item."""
        place = self.request_id.place_id
        if not self.product_id or not place:
            return 0.0
        product = self.product_id.with_company(place.company_id).with_context(location=place.warehouse_id.lot_stock_id.id)
        return max(product.uom_id._compute_quantity(product.free_qty, self.uom_id or product.uom_id, rounding_method="DOWN"), 0.0)

    @api.depends("uom_id", "move_ids.state", "move_ids.quantity", "move_ids.product_uom_qty", "move_ids.origin_returned_move_id")
    def _compute_moves(self):
        unit = move_uom_field(self.env)
        for line in self:
            moves = line.move_ids.filtered(lambda move: move.state != "cancel" and not move.origin_returned_move_id)
            done = moves.filtered(lambda move: move.state == "done")
            total = lambda some, name: sum(move[unit]._compute_quantity(move[name], line.uom_id, round=False) for move in some)
            line.qty_issued = total(done, "quantity")
            line.qty_moving = total(moves - done, "product_uom_qty")
            line.qty_reserved = total(moves - done, "quantity")

    @api.depends("uom_id", "purchase_line_ids.order_id.state", "purchase_line_ids.product_qty", "purchase_line_ids.qty_received", "purchase_line_ids.date_planned",
                 "purchase_line_ids.move_ids.state", "purchase_line_ids.move_ids.quantity", "purchase_line_ids.move_ids.product_uom_qty",
                 "purchase_line_ids.move_ids.move_dest_ids.state", "purchase_line_ids.move_ids.move_dest_ids.quantity",
                 "purchase_line_ids.move_ids.move_dest_ids.move_dest_ids.state", "purchase_line_ids.move_ids.move_dest_ids.move_dest_ids.quantity")
    def _compute_purchases(self):
        unit = purchase_uom_field(self.env)
        for line in self:
            bought = line.purchase_line_ids.filtered(lambda rec: rec.order_id.state != "cancel")
            line.qty_bought = sum(rec[unit]._compute_quantity(rec.product_qty, line.uom_id, round=False) for rec in bought)
            coming = {rec: line._coming(rec) for rec in bought}
            line.qty_incoming = sum(coming.values())
            open_days = [rec.date_planned for rec in bought if rec.order_id.state in ("purchase", "done") and coming[rec] > 0 and rec.date_planned]
            line.expected_on = min(open_days) if open_days else False

    def _coming(self, purchase_line):
        """What was bought and is not on the shelves yet. Counted from the receipts, because a vendor may deliver less for good,
        and because in a store with receipt steps the goods are not there before they are put away."""
        if purchase_line.order_id.state not in ("purchase", "done"):
            return purchase_line[purchase_uom_field(self.env)]._compute_quantity(purchase_line.product_qty, self.uom_id, round=False)
        unit, shelves = move_uom_field(self.env), self.request_id.place_id.warehouse_id.lot_stock_id
        total = lambda some, name: sum(move[unit]._compute_quantity(move[name], self.uom_id, round=False) for move in some)
        on_shelves = lambda move: (move.location_dest_id.parent_path or "").startswith(shelves.parent_path or "-")
        receipts = purchase_line.move_ids.filtered(lambda move: move.state != "cancel" and move.location_dest_id.usage != "supplier" and not move.origin_returned_move_id)
        received = receipts.filtered(lambda move: move.state == "done")
        waiting, step, seen = 0.0, received.filtered(lambda move: not on_shelves(move)), self.env["stock.move"]
        if step:
            waiting, seen = total(step, "quantity"), received
            while step:
                step = step.move_dest_ids - seen
                seen |= step
                waiting -= total(step.filtered(lambda move: move.state == "done" and on_shelves(move)), "quantity")
        return total(receipts - received, "product_uom_qty") + max(waiting, 0.0)

    @api.depends("state", "closed", "quantity", "qty_issued", "qty_moving", "qty_reserved", "qty_incoming", "expected_on")
    def _compute_stage(self):
        for line in self:
            if line.closed:
                stage = "closed"
            elif line.state not in ("approved", "supply", "done"):
                stage = "new"
            elif line._covered(line.qty_issued):
                stage = "done"
            elif line.qty_reserved and line._covered(line.qty_issued + line.qty_reserved):
                stage = "ready"
            elif line.qty_issued:
                stage = "part"
            elif line.qty_incoming:
                stage = "order" if line.expected_on else "rfq"
            else:
                stage = "wait" if line.qty_moving else "todo"
            line.stage = stage

    def _compare(self, one, other):
        return float_compare(one, other, precision_digits=self.env["decimal.precision"].precision_get(QTY_DIGITS))

    def _covered(self, qty):
        self.ensure_one()
        return self._compare(qty, self.quantity) >= 0

    # ------------------------------------------------------------------ checks
    @api.constrains("quantity", "product_id", "description", "uom_id")
    def _check_item(self):
        for line in self:
            if line._compare(line.quantity, 0) <= 0:
                raise ValidationError(self.env._("The quantity must be more than zero."))
            if not line.product_id and not (line.description or "").strip():
                raise ValidationError(self.env._("Choose a product, or write what you need."))
            if line.product_id and not same_kind_of_unit(line.uom_id, line.product_id.uom_id):
                raise ValidationError(self.env._("%(product)s can't be counted in %(unit)s.", product=line.product_id.display_name, unit=line.uom_id.name))
            if line.product_id.type == "service":
                raise ValidationError(self.env._("%s is a service, and nothing the store can hand out.", line.product_id.display_name))
            if "is_kits" in line.product_id._fields and line.sudo().product_id.is_kits:
                raise ValidationError(self.env._("%s is a kit. Ask for its parts instead.", line.product_id.display_name))

    def _check_change(self, names):
        """Who may still change what: the person who asked until it is sent, the approver the quantity, the store the product."""
        for line in self:
            request = line.request_id
            if request.can_edit or (request.can_approve and names <= {"quantity", "sequence"}):
                continue
            # Somebody in the store can't change what was approved for themselves, only pick the product for their own words.
            own = request.approver_id and self.env.user in request.requester_id | request.sent_by_id
            if own and (line.product_id or not names <= {"product_id", "uom_id", "sequence"}):
                raise UserError(self.env._("%s was approved as it is. Make a new request for something else.", line.display_name or request.name))
            if request.can_supply and not line.closed and names <= {"quantity", "product_id", "uom_id", "sequence"} and not line.sudo().move_ids and not line.sudo().purchase_line_ids:
                continue
            raise UserError(self.env._("%s can't be changed any more.", line.display_name or request.name))

    # ------------------------------------------------------------------ records
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        lines = super().create(vals_list)
        if not self.env.su:
            lines._check_change({"request_id"})
        return lines

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | {"request_id"})
            self._check_change(set(vals))
        before = {line.id: (line.display_name, line.quantity, line.uom_id.name) for line in self} if {"product_id", "quantity", "uom_id"} & set(vals) else {}
        result = super().write(vals)
        for line in self.filtered(lambda rec: rec.id in before and rec.state != "draft"):
            now = (line.display_name, line.quantity, line.uom_id.name)
            if now != before[line.id]:
                line.request_id._tell(self.env._("Changed: %(before)s is now %(after)s.", before="%s, %g %s" % before[line.id], after="%s, %g %s" % now),
                                      approver=line.state in OPEN)
        return result

    def unlink(self):
        if not self.env.su:
            self._check_change({"request_id"})
        return super().unlink()

    # ------------------------------------------------------------------ steps of the store
    def _need_store(self):
        for line in self:
            check_access(line, "read")
            if not self.env.user.has_group(STORE):
                raise AccessError(self.env._("Only the store can do this."))
            if line.request_id.state not in OPEN:
                raise UserError(self.env._("%s is not waiting for the store.", line.request_id.name))

    def action_supply(self):
        self._need_store()
        return self.env["matreq.supply"]._open(self)

    def action_open_request(self):
        return self.request_id.action_open()

    def action_close(self):
        self.ensure_one()
        self._need_store()
        return self.env["matreq.reason"]._open("close", line=self)

    def _close(self, reason):
        self._need_store()
        for line in self:
            if line.closed or line._covered(line.qty_issued):
                raise UserError(self.env._("%s is already settled.", line.display_name))
            line.sudo().write({"closed": True, "close_reason": reason})
            line._cancel_moves()
            line.request_id._tell(self.env._("%(item)s will not be supplied: %(reason)s", item=line.display_name, reason=reason))
            line._mention_purchases()
        self.request_id._refresh_state()

    def action_reopen(self):
        for line in self:
            check_access(line, "read")
            if not self.env.user.has_group(STORE) or not line.closed or line.request_id.state not in OPEN + ("done",):
                raise UserError(self.env._("This item can't be opened again."))
            line.sudo().write({"closed": False, "close_reason": False})
        self.request_id._refresh_state()
        return True

    def _cancel_moves(self):
        self.sudo().move_ids.filtered(lambda move: move.state not in ("done", "cancel"))._action_cancel()

    def _mention_purchases(self):
        """What is being bought stays with the buyer, who may need it for something else. The app says so."""
        for request in self.request_id:
            orders = (self & request.line_ids).sudo().purchase_line_ids.order_id.filtered(lambda order: order.state != "cancel")
            if orders:
                request.sudo().message_post(body=self.env._("Still being bought for this request: %s. Cancel it there if nobody needs it.", ", ".join(orders.mapped("name"))),
                                            subtype_xmlid="mail.mt_note")
