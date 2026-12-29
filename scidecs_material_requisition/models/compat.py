# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import _
from odoo import models, release
from odoo.exceptions import AccessError

STORE = "scidecs_material_requisition.group_matreq_store"
MANAGER = "scidecs_material_requisition.group_matreq_manager"

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields

# The groups given to a user directly.
OWN_GROUPS_FIELD = "group_ids" if ODOO_MAJOR >= 19 else "groups_id"

# The decimal precision of quantities was renamed in Odoo 19.
QTY_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"

# Odoo 20 draws icons with another font, under other names.
NEW_ICONS = {"fa-truck": "local_shipping", "fa-credit-card": "credit_card", "fa-list": "format_list_bulleted"} if ODOO_MAJOR >= 20 else {}


def use_new_icons(arch):
    for button in arch.xpath("//button[@icon]"):
        button.set("icon", NEW_ICONS.get(button.get("icon"), button.get("icon")))


def lock_new_items(arch):
    """Who may add or delete an item is an option of the field up to Odoo 19, and an attribute of it in 20."""
    if ODOO_MAJOR >= 20:
        for field in arch.xpath("//field[@name='line_ids'][contains(@options, 'can_edit')]"):
            field.attrib.pop("options")
            field.set("create", "can_edit")
            field.set("delete", "can_edit")


def refuse_values(records, vals, protected=()):
    """Odoo lets anyone with write access store a value in a field that is normally worked out, such as a total.
    Refuse those, and the ones only the app's own steps may set."""
    for name in vals:
        field = records._fields.get(name)
        if field and (name in protected or field.related or (field.compute and field.readonly)):
            raise AccessError(_("%s can't be typed in. The app fills it in.", field._description_string(records.env)))


def without_defaults(records, names):
    """``default_...`` keys in the context of a call are values too: drop those for ``names`` and for worked out fields."""
    def allowed(key):
        field = records._fields.get(key[8:]) if key.startswith("default_") else None
        return not field or not (key[8:] in names or field.related or (field.compute and field.readonly))
    return records.with_context({key: value for key, value in records.env.context.items() if allowed(key)}) if any(
        not allowed(key) for key in records.env.context) else records


def move_uom_field(env):
    """``product_uom`` on stock.move was renamed ``uom_id`` in Odoo 20."""
    return "product_uom" if "product_uom" in env["stock.move"]._fields else "uom_id"


def is_stocked(product):
    return product.is_storable if "is_storable" in product._fields else product.type == "product"


def storable_values(env):
    """Values of a stocked product; up to Odoo 17 it was a product type of its own."""
    return {"type": "consu", "is_storable": True} if has_field(env, "product.template", "is_storable") else {"detailed_type": "product"}


def check_access(records, operation):
    """Raise ``AccessError`` when the user may not do ``operation`` on ``records``."""
    if ODOO_MAJOR >= 18:
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)


def purchase_uom_field(env):
    """``product_uom`` on purchase.order.line became ``product_uom_id`` in Odoo 19 and ``uom_id`` in 20."""
    return next(name for name in ("product_uom", "product_uom_id", "uom_id") if name in env["purchase.order.line"]._fields)


def same_kind_of_unit(one, other):
    """Units have a category up to Odoo 18 and a common reference unit from 19."""
    return one.category_id == other.category_id if "category_id" in one._fields else one == other or one._has_common_reference(other)
