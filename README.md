# Material Requisition

Staff ask for material, the store gives what it has and buys only what is missing. Everybody sees where each item is.
Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_material_requisition` into your addons folder, restart Odoo, update the apps list and install **Material Requisition**.
Inventory and Purchase are installed with it. The user *Administrator* becomes *Material Requests: Manager*.
Every employee can ask for material without a role. Give *Storekeeper* and *Manager* to others in their user form.

## Use

1. **Material Requests > New.** Add products, or write what you need in your own words. Press *Submit*.
2. If the place has an approver, that person approves, lowers a quantity or refuses with a reason.
3. The store opens the request, or ticks several lines in **Items to Supply**, and presses *Supply*. The window shows for each
   item what the store has, what is on its way and what is missing.
4. *Supply* makes one transfer for each request, and one draft request for quotation for each vendor with the missing part.
5. The store validates the transfer in Inventory when it hands the goods over. The request is done when every item is.

## Places

A place uses material: a workshop, a kitchen, a site. It says which store supplies it, who approves, and who works there.
By default the goods go to the location *Material Used* and leave your stock. For a van or site store that you count, choose
its own stock location instead. If a place has people, only they, its approver and the store can ask for it. After installing there is one place, *General use*, for each company with a warehouse. It has no approver and
is open to everyone: give it an approver, or archive it, if every request must be approved.

## Good to know

- Transfers have their own operation type, *Material Requests*, for each warehouse, so they are one tile in Inventory.
- Odoo decides which waiting transfer gets goods that arrive: urgent first, then the earlier date. Goods bought for one request
  can go to a more urgent one.
- A buyer needs both the *Storekeeper* role and Odoo's Purchase rights. A storekeeper without them supplies what is there, and
  a buyer presses *Supply* on the same request later.
- If a transfer is cancelled, or validated without a backorder, the open part goes back to the store.
- A cancelled purchase counts as missing again. Cancelling a request or closing an item does not cancel a purchase: the app
  names it on the request.
- Nobody approves a request they asked for or sent, and the store can't change what was approved for itself. If an approver's
  user is archived, requests wait for a manager.
- With receipts in two or three steps, bought goods count as on their way until they are put away.
- Kits can't be requested. Ask for their parts.
- Returns use Odoo's own *Return*. They don't open the request again.

## Limits to know about

- One approver for each place, no levels by amount and no budgets.
- No cost on projects or jobs, and no link to manufacturing orders.
- People without an Odoo login can't ask.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Material Requests > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never names, products, quantities, places or the content of a request.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
