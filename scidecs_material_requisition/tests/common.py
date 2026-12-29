# -*- coding: utf-8 -*-
from odoo import fields
from odoo.fields import Command

from ..models.compat import OWN_GROUPS_FIELD, storable_values

APP = "scidecs_material_requisition."


class MatreqMixin:
    """A workshop with a member, an approver, a storekeeper and a buyer; bolts in stock and one vendor."""

    @classmethod
    def _set_up_matreq(cls):
        env = cls.env
        cls.company = env.company
        cls.store = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.asker = cls._user("asker")
        cls.colleague = cls._user("colleague")
        cls.stranger = cls._user("stranger")
        cls.approver = cls._user("approver")
        cls.keeper = cls._user("keeper", APP + "group_matreq_store")
        cls.buyer = cls._user("buyer", APP + "group_matreq_store", "purchase.group_purchase_user")
        cls.manager = cls._user("manager", APP + "group_matreq_manager")
        cls.place = env["matreq.place"].create({"name": "Workshop", "warehouse_id": cls.store.id, "approver_id": cls.approver.id, "member_ids": [Command.set((cls.asker | cls.colleague).ids)]})
        cls.free_place = env["matreq.place"].create({"name": "Kitchen", "warehouse_id": cls.store.id})
        cls.vendor, cls.vendor2 = env["res.partner"].create([{"name": "Bolt Supply"}, {"name": "Paint Supply"}])
        cls.bolt = cls._product("Bolt", cls.vendor)
        cls.paint = cls._product("Paint", cls.vendor2)
        cls.unit = env.ref("uom.product_uom_unit")
        cls.dozen = env.ref("uom.product_uom_dozen")

    @classmethod
    def _user(cls, name, *groups, companies=None):
        companies = companies or cls.env.company
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": name.title(), "login": "matreq_%s" % name, "password": "matreq_%s" % name, "email": "%s@example.com" % name,
            "company_id": companies[0].id, "company_ids": [Command.set(companies.ids)],
            OWN_GROUPS_FIELD: [Command.set([cls.env.ref(group).id for group in ("base.group_user", *groups)])]})

    @classmethod
    def _product(cls, name, vendor=None):
        return cls.env["product.product"].create(dict(storable_values(cls.env), name=name, seller_ids=[Command.create({"partner_id": vendor.id, "price": 2})] if vendor else []))

    def _stock(self, product, qty, store=None):
        self.env["stock.quant"]._update_available_quantity(product, (store or self.store).lot_stock_id, qty)

    def _request(self, *items, user=None, place=None, submit=True, **vals):
        """items: (product or text, quantity)"""
        request = self.env["matreq.request"].with_user(user or self.asker).create(dict({"place_id": (place or self.free_place).id, "line_ids": [
            Command.create(dict({"description": what} if isinstance(what, str) else {"product_id": what.id}, quantity=qty)) for what, qty in items]}, **vals))
        if submit:
            request.action_submit()
        return request

    def _open(self, records, user):
        """The Supply window as the user sees it."""
        return self.env["matreq.supply"].with_user(user).browse(records.with_user(user).action_supply()["res_id"])

    def _supply(self, records, user=None):
        window = self._open(records, user or self.buyer)
        window.action_confirm()
        return window

    def _hand_over(self, picking, qty=None, backorder=True):
        """What the storekeeper does in Inventory."""
        picking = picking.with_user(self.keeper)
        for move in picking.move_ids:
            if qty is not None:
                move.quantity = qty
            move.picked = True
        picking.with_context(skip_backorder=True, **({} if backorder else {"picking_ids_not_to_backorder": picking.ids})).button_validate()

    def _receive(self, order):
        order = order.sudo()
        order.button_confirm()
        for move in order.picking_ids.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        order.picking_ids.with_context(skip_backorder=True).button_validate()

    def _day(self, days=0):
        return fields.Date.add(fields.Date.context_today(self.env.user), days=days)
