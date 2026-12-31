import frappe

from servicedesk import appointments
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
	# "Wartet auf Kunde" ist kein eigener Schritt, sondern eine Pause innerhalb der Bearbeitung
	context.waiting = issue.sd_status == "Wartet auf Kunde"
	context.approval = issue.sd_approval_requested and {
		"state": issue.sd_approval,
		"text": issue.sd_approval_text,
		"by": issue.sd_approval_by,
		"on": issue.sd_approval_on,
		"note": issue.sd_approval_note,
	}
	visit = appointments.current(issue.name)
	context.visit = visit and {
		"when": appointments.label(visit.starts_on),
		"address": visit.address,
		"can_cancel": appointments.can_cancel(visit),
	}
	context.can_book = not visit and appointments.booking_open(issue)
	context.merged_into = issue.sd_merged_into
	context.steps = STEPS
	context.step = STEPS.index(issue.sd_status) if issue.sd_status in STEPS else 2 if context.waiting else 0
	context.thread = get_thread(issue)
	context.files = get_customer_files(issue)
