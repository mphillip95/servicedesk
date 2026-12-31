import frappe

from servicedesk import appointments
from servicedesk.api.portal import get_slots, get_ticket
from servicedesk.portal_page import prepare

no_cache = 1


def get_context(context):
	prepare(context, "Vor-Ort-Termin")
	issue = get_ticket(frappe.form_dict.get("name") or "")
	if appointments.current(issue.name) or not appointments.booking_open(issue):
		frappe.local.flags.redirect_location = f"/servicedesk/ticket?name={frappe.utils.quoted(issue.name)}"
		raise frappe.Redirect(302)
	context.ticket = {"name": issue.name, "subject": issue.subject}
	context.weekdays = appointments.WEEKDAYS
	context.duration = frappe.db.get_single_value("Servicedesk Settings", "booking_duration") or 60
	context.update(get_slots(issue))
	customer = (
		frappe.db.get_value("Customer", issue.customer, ["primary_address", "mobile_no"], as_dict=True)
		or frappe._dict()
	)
	lines = (customer.primary_address or "").replace("<br>", "\n")
	context.address = "\n".join(filter(None, (x.strip() for x in frappe.utils.strip_html(lines).split("\n"))))
	context.phone = customer.mobile_no or ""
