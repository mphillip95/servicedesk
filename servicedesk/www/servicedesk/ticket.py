import frappe

from servicedesk.api.portal import get_customer_files, get_thread, get_ticket
from servicedesk.portal_page import prepare

no_cache = 1
STEPS = ["Neu", "Zugewiesen", "In Bearbeitung", "Geschlossen"]


def get_context(context):
	prepare(context, "Ticket")
	issue = get_ticket(frappe.form_dict.get("name") or "")
	context.title = f"{issue.name}: {issue.subject}"
	# Nur die gezeigten Werte, nicht das ganze Dokument
	context.ticket = {
		"name": issue.name,
		"subject": issue.subject,
		"status": issue.sd_status,
		"type": issue.issue_type,
		"priority": issue.priority,
		"created": issue.creation,
		"modified": issue.modified,
		"responsible": frappe.utils.get_fullname(issue.sd_responsible) if issue.sd_responsible else None,
		"device": issue.sd_device and frappe.db.get_value("Servicedesk Device", issue.sd_device, "hostname"),
	}
	context.steps = STEPS
	context.step = STEPS.index(issue.sd_status) if issue.sd_status in STEPS else 0
	context.thread = get_thread(issue)
	context.files = get_customer_files(issue)
