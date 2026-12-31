import frappe
from frappe.utils import cint

from servicedesk.api.knowledge import portal_enabled
from servicedesk.api.portal import PAGE, get_contracts, list_tickets
from servicedesk.portal_page import prepare

no_cache = 1


def get_context(context):
	prepare(context, "Meine Tickets")
	state = frappe.form_dict.get("status")
	context.state = state if state in ("offen", "geschlossen", "alle") else "offen"
	context.search = (frappe.form_dict.get("q") or "")[:100]
	context.start = max(0, cint(frappe.form_dict.get("start")))
	context.page = PAGE
	context.contracts = get_contracts()
	context.wissen = portal_enabled()
	context.update(list_tickets(context.state, context.search, context.start))
