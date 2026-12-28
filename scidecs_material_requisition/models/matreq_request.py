# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .compat import MANAGER, STORE, check_access, lock_new_items, refuse_values, use_new_icons, without_defaults

OWN_STEPS = {"name", "state", "asked_on", "sent_by_id", "approver_id", "decided_by_id", "decided_on", "refuse_reason"}
OPEN = ("approved", "supply")


class MatreqRequest(models.Model):
    _name = "matreq.request"
    _description = "Material Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "priority desc, date_needed, id desc"
    _mail_post_access = "read"
    _rec_names_search = ["name", "place_id.name", "requester_id.name"]

    name = fields.Char(string="Request", readonly=True, default="/", copy=False, required=True)
    state = fields.Selection([("draft", "Draft"), ("submitted", "To Approve"), ("approved", "To Supply"), ("supply", "Being Supplied"), ("done", "Done"),
                              ("refused", "Refused"), ("cancelled", "Cancelled")], string="Status", default="draft", required=True, readonly=True, copy=False,
                             tracking=True, index=True)
    requester_id = fields.Many2one("res.users", string="Asked by", required=True, index=True, copy=False, default=lambda self: self.env.user, domain=[("share", "=", False)])
    place_id = fields.Many2one("matreq.place", string="Place", required=True, index=True, ondelete="restrict", tracking=True, default=lambda self: self._default_place(),
                               domain="[('company_id', 'in', allowed_company_ids), ('may_ask', '=', True)]", help="Where the material is used.")
    company_id = fields.Many2one(related="place_id.company_id", store=True, index=True)
    date_needed = fields.Date(string="Needed on", required=True, default=fields.Date.context_today, tracking=True)
    priority = fields.Selection([("0", "Normal"), ("1", "Urgent")], default="0")
    reason = fields.Char(string="What For", help="For example the job, machine or event.")
    line_ids = fields.One2many("matreq.line", "request_id", string="Items", copy=True)
    line_count = fields.Integer(compute="_compute_line_count", string="Items ", store=True)
    asked_on = fields.Datetime(readonly=True, copy=False)
    sent_by_id = fields.Many2one("res.users", string="Sent by", readonly=True, copy=False)
    approver_id = fields.Many2one("res.users", string="Approver", readonly=True, copy=False, index=True)
    decided_by_id = fields.Many2one("res.users", string="Decided by", readonly=True, copy=False)
    decided_on = fields.Datetime(readonly=True, copy=False)
    refuse_reason = fields.Char(readonly=True, copy=False)
    can_approve = fields.Boolean(compute="_compute_can")
    can_supply = fields.Boolean(compute="_compute_can")
    can_edit = fields.Boolean(compute="_compute_can")
    can_cancel = fields.Boolean(compute="_compute_can")
    picking_count = fields.Integer(compute="_compute_documents", compute_sudo=True, string="Transfers")
    purchase_count = fields.Integer(compute="_compute_documents", compute_sudo=True, string="Purchases")

    # ------------------------------------------------------------------ defaults and computed
    @api.model
    def _default_place(self):
        """The place the user belongs to, else the last one used, else the only one there is."""
        places = self.env["matreq.place"]
        companies = [("company_id", "in", self.env.companies.ids)]
        own = places.search(companies + [("member_ids", "in", self.env.uid)], limit=1)
        last = own or self.search(companies + [("requester_id", "=", self.env.uid), ("place_id.active", "=", True)], order="id desc", limit=1).place_id.filtered("may_ask")
        some = last or places.search(companies + [("may_ask", "=", True)], limit=2)
        return some if len(some) == 1 else places

    @api.depends("line_ids")
    def _compute_line_count(self):
        for request in self:
            request.line_count = len(request.line_ids)

    @api.depends("state", "approver_id", "requester_id", "sent_by_id", "place_id.approver_id")
    @api.depends_context("uid")
    def _compute_can(self):
        user = self.env.user
        store = user.has_group(STORE)
        for request in self:
            request.can_approve = request.state == "submitted" and request._may_decide(user)
            request.can_supply = request.state in OPEN and store
            mine = store or request.requester_id == user
            request.can_cancel = request.state in ("draft", "submitted", "approved") and mine or request.state == "supply" and store
            request.can_edit = request.state == "draft" and mine

    def _may_decide(self, user):
        """The approver, or a manager in the approver's place. Nobody decides about a request they asked for or sent."""
        self.ensure_one()
        return user not in self.requester_id | self.sent_by_id and (user in self.approver_id | self.sudo().place_id.approver_id or user.has_group(MANAGER))

    def _compute_documents(self):
        for request in self:
            request.picking_count = len(request.line_ids.move_ids.picking_id)
            request.purchase_count = len(request.line_ids.purchase_line_ids.order_id)

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        lock_new_items(arch)
        return arch, view

    # ------------------------------------------------------------------ records
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        requests = super().create(vals_list)
        requests._check_requester()
        requests._check_place()
        for request in requests.filtered(lambda rec: rec.name == "/"):
            request.sudo().name = self.env["ir.sequence"].sudo().with_company(request.company_id).next_by_code("matreq.request") or "/"
        return requests

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS)
            if {"place_id", "requester_id", "reason", "date_needed", "priority"} & set(vals):
                for request in self:
                    if not request.can_edit and not (request.can_supply and {"date_needed", "priority"} >= {"place_id", "requester_id", "reason", "date_needed", "priority"} & set(vals)):
                        raise UserError(self.env._("%s can't be changed any more. Write a message below, or cancel it and make a copy.", request.name))
        result = super().write(vals)
        if "requester_id" in vals:
            self._check_requester()
        if "place_id" in vals:
            self._check_place()
        return result

    def _check_place(self):
        """The people of a place are the ones its approver knows, so others can't ask in its name."""
        for request in self:
            if not self.env.su and not request.place_id.may_ask:
                raise UserError(self.env._("You are not one of the people of %s. Choose another place.", request.place_id.name))

    def _check_requester(self):
        if not self.env.su and any(request.requester_id != self.env.user for request in self) and not self.env.user.has_group(STORE):
            raise AccessError(self.env._("Only the store can enter a request for somebody else."))

    def unlink(self):
        if any(request.state not in ("draft", "cancelled") or request.sudo().line_ids.move_ids or request.sudo().line_ids.purchase_line_ids for request in self):
            raise UserError(self.env._("Only a draft can be deleted. Cancel the request instead."))
        return super().unlink()

    def _need(self, allowed, *states):
        for request in self:
            check_access(request, "read")
            if states and request.state not in states:
                raise UserError(self.env._("This step is not possible for %s now.", request.name))
            if not self.env.su and not allowed(request):
                raise AccessError(self.env._("You can't do this step for %s.", request.name))

    def _mine_or_store(self, request):
        return request.requester_id == self.env.user or self.env.user.has_group(STORE)

    def _tell(self, body, approver=False):
        """A message to the person who asked, unless that person did it, and to the approver if something approved has changed."""
        self.ensure_one()
        people = (self.requester_id | (self.approver_id if approver else self.requester_id)) - self.env.user
        self.sudo().message_post(body=body, partner_ids=people.partner_id.ids, author_id=self.env.user.partner_id.id, subtype_xmlid="mail.mt_note")

    # ------------------------------------------------------------------ steps
    def action_submit(self):
        self._need(self._mine_or_store, "draft")
        for request in self:
            if not request.line_ids:
                raise UserError(self.env._("Add at least one item."))
            approver = request.place_id.sudo().with_context(active_test=False).approver_id
            free = not approver or approver == self.env.user
            request.sudo().write({"asked_on": fields.Datetime.now(), "sent_by_id": self.env.uid, "approver_id": approver.id, "refuse_reason": False,
                                  "decided_by_id": self.env.uid if approver and free else False, "decided_on": fields.Datetime.now() if approver and free else False,
                                  "state": "approved" if free else "submitted"})
            # An approver who has left can't be asked: the request waits for a manager, and is not let through.
            if request.state == "submitted" and approver.active:
                request.sudo().activity_schedule("mail.mail_activity_data_todo", user_id=approver.id, summary=self.env._("Approve material request"))
        return True

    def action_approve(self):
        self._need(lambda request: request._may_decide(self.env.user), "submitted")
        for request in self:
            if not request.line_ids:
                raise UserError(self.env._("Nothing is left on %s. Refuse it instead.", request.name))
            request._close_activities()
            request.sudo().write({"state": "approved", "decided_by_id": self.env.uid, "decided_on": fields.Datetime.now()})
            request._tell(self.env._("Approved. The store will supply it."))
        return True

    def _refuse(self, reason):
        self._need(lambda request: request._may_decide(self.env.user), "submitted")
        for request in self:
            request._close_activities()
            request.sudo().write({"state": "refused", "decided_by_id": self.env.uid, "decided_on": fields.Datetime.now(), "refuse_reason": reason})
            request._tell(self.env._("Refused: %s", reason))

    def action_refuse(self):
        self.ensure_one()
        self._need(lambda request: request._may_decide(self.env.user), "submitted")
        return self.env["matreq.reason"]._open("refuse", request=self)

    def action_cancel(self):
        self._need(self._mine_or_store, "draft", "submitted", "approved", "supply")
        for request in self:
            lines = request.sudo().line_ids
            if any(line.qty_issued for line in lines):
                raise UserError(self.env._("Part of %s is already handed over. Close the other items instead.", request.name))
            if request.state == "supply" and not self.env.user.has_group(STORE):
                raise UserError(self.env._("The store is already working on %s. Ask them to cancel it.", request.name))
            request._close_activities()
            # First the status: cancelling the transfer must not put the request back to the store.
            request.sudo().state = "cancelled"
            lines._cancel_moves()
            lines._mention_purchases()
        return True

    def action_draft(self):
        self._need(self._mine_or_store, "refused", "cancelled")
        for request in self:
            if request.sudo().line_ids.move_ids or request.sudo().line_ids.purchase_line_ids:
                raise UserError(self.env._("The store already worked on %s. Make a copy instead.", request.name))
            request.sudo().state = "draft"
            request.sudo().line_ids.write({"closed": False, "close_reason": False})
        return True

    def _close_activities(self):
        self.sudo().activity_unlink(["mail.mail_activity_data_todo"])

    def action_supply(self):
        self._need(lambda request: self.env.user.has_group(STORE), *OPEN)
        return self.line_ids.action_supply()

    def _refresh_state(self):
        """After every change of a transfer or an item: done, being supplied, or waiting for the store again."""
        for request in self.sudo().exists().filtered(lambda rec: rec.state in ("approved", "supply", "done")):
            lines = request.line_ids
            moving = any(line.qty_moving for line in lines)
            if lines and not moving and all(line.closed or line._covered(line.qty_issued) for line in lines):
                state = "done"
            else:
                state = "supply" if moving else "approved"
            if state != request.state:
                request.state = state
                if state == "done":
                    request._tell(self.env._("Everything on this request is settled."))

    # ------------------------------------------------------------------ documents
    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form", "views": [(False, "form")]}

    def _documents(self, name, model, ids):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "list,form", "domain": [("id", "in", ids)], "context": {"create": False}}
        return dict(action, view_mode="form", res_id=ids[0]) if len(ids) == 1 else action

    def action_pickings(self):
        self.ensure_one()
        return self._documents(self.env._("Transfers"), "stock.picking", self.line_ids.move_ids.picking_id.ids)

    def action_purchases(self):
        self.ensure_one()
        return self._documents(self.env._("Purchases"), "purchase.order", self.line_ids.purchase_line_ids.order_id.ids)
