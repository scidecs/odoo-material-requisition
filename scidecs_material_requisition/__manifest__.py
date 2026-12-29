# -*- coding: utf-8 -*-
{
    "name": "Material Requisition",
    "summary": "Staff ask, the store gives what it has and buys the rest",
    "description": """
Material Requisition
====================
Staff ask, the store gives what it has and buys the rest. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.0",
    "category": "Inventory/Inventory",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-material-requisition",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "stock", "purchase", "purchase_stock"],
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/matreq_data.xml",
        "views/matreq_request_views.xml",
        "views/matreq_setup_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
