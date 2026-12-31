"""Monatsberichte für Kunden, die einen bekommen sollen."""

import frappe
from frappe.utils import add_days, get_first_day, nowdate

from servicedesk.utils import settings, support_users


def run():
	"""Läuft in den ersten Tagen des Monats täglich, damit ein Ausfall am 1. nicht den Bericht kostet."""
	end = add_days(get_first_day(nowdate()), -1)
	start = get_first_day(end)
	if frappe.utils.getdate(nowdate()).day > 5:
		return
	waiting = 0
	for customer in frappe.get_all(
		"Customer", {"sd_report_monthly": 1, "disabled": 0}, ["name", "sd_report_email", "email_id"]
	):
		frappe.db.savepoint("sd_report")
		try:
			waiting += create(customer, start, end)
		except Exception:
			frappe.db.rollback(save_point="sd_report")
			frappe.log_error(title=f"Servicedesk: Monatsbericht für {customer.name} fehlgeschlagen")
	if waiting:
		notify_team(waiting)


def create(customer, start, end) -> int:
	"""Liefert 1, wenn der Bericht noch von Hand freigegeben werden muss."""
	key = {"customer": customer.name, "from_date": start, "to_date": end, "auto": 1}
	if frappe.db.exists("Servicedesk Customer Report", key):
		return 0
	doc = frappe.new_doc("Servicedesk Customer Report")
	# Im Portal verborgene Tickets gehören nicht in einen Bericht, den niemand mehr ansieht
	doc.update({**key, "include_internal": 0, "send_to": customer.sd_report_email or customer.email_id})
	if not doc.get_report().tickets:
		return 0
	doc.insert(ignore_permissions=True)
	if settings().report_send != "Sofort senden" or not doc.send_to:
		return 1
	doc.deliver()
	return 0


def notify_team(count: int):
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = support_users()
	if users:
		enqueue_create_notification(
			users,
			{
				"type": "Alert",
				"document_type": "Servicedesk Customer Report",
				"subject": f"{count} Monatsberichte warten auf die Freigabe",
				"from_user": frappe.session.user,
			},
		)
