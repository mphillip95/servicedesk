import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime, nowdate

from servicedesk.utils import DONE, mail_customer, notify, settings, support_users

NEW, ASSIGNED, WORKING, CLOSED = "Neu", "Zugewiesen", "In Bearbeitung", "Geschlossen"


def validate(doc, method=None):
	apply_portal_values(doc)
	validate_responsible(doc)
	validate_device(doc)
	sync_status(doc)


def apply_portal_values(doc):
	"""ERPNext setzt Kunde und Status zurück, sobald ein Portalbenutzer speichert.

	Das Portal hat beide Werte bereits geprüft und reicht sie über Flags durch. Dieser Hook läuft nach
	dem Issue-Controller und vor der SLA-Zuordnung, die den Kunden braucht.
	"""
	if doc.flags.sd_portal_customer:
		doc.customer = doc.flags.sd_portal_customer
		doc.customer_name = frappe.db.get_value("Customer", doc.customer, "customer_name")
	if doc.flags.sd_portal_status:
		doc.sd_status = doc.flags.sd_portal_status


def validate_responsible(doc):
	if not doc.sd_responsible or not doc.has_value_changed("sd_responsible"):
		return
	user = frappe.db.get_value("User", doc.sd_responsible, ["enabled", "user_type"], as_dict=True)
	if not user or not user.enabled or user.user_type != "System User":
		frappe.throw(_("Verantwortlich kann nur ein aktiver interner Benutzer sein."))


def validate_device(doc):
	if not doc.sd_device or not (doc.has_value_changed("sd_device") or doc.has_value_changed("customer")):
		return
	customer = frappe.db.get_value("Servicedesk Device", doc.sd_device, "customer")
	if not customer:
		return
	if not doc.customer:
		doc.customer = customer
	elif doc.customer != customer:
		frappe.throw(_("Das Gerät gehört zu {0}, nicht zum Kunden dieses Tickets.").format(customer))


def sync_status(doc):
	"""Hält sd_status und den ERPNext-Status zusammen, egal welcher von beiden geändert wurde."""
	before = doc.get_doc_before_save()
	doc.sd_status = doc.sd_status or NEW

	core_changed = bool(before) and before.status != doc.status
	own_changed = not before or (before.sd_status or NEW) != doc.sd_status

	if core_changed and not own_changed:
		if doc.status in DONE:
			doc.sd_status = CLOSED
		elif doc.sd_status == CLOSED:
			doc.sd_status = open_state(doc.sd_responsible)
	elif doc.sd_status == CLOSED:
		if doc.status not in DONE:
			doc.status = "Closed"
	elif doc.status in DONE:
		if before:
			doc.status = "Open"
		else:
			doc.sd_status = CLOSED

	if doc.sd_responsible and doc.sd_status == NEW:
		doc.sd_status = ASSIGNED
	elif not doc.sd_responsible and doc.sd_status == ASSIGNED:
		doc.sd_status = NEW

	# ERPNext v15 merkt sich das Datum nur mit SLA, die Auswertung braucht es immer
	if doc.sd_status != CLOSED:
		doc.sd_closed_on = None
	elif not doc.sd_closed_on:
		doc.sd_closed_on = now_datetime()


def open_state(responsible) -> str:
	return ASSIGNED if responsible else NEW


def after_insert(doc, method=None):
	if not (doc.via_customer_portal or doc.email_account):
		return
	if not doc.sd_responsible:
		notify(support_users(), f"Neues Ticket {doc.name}: {escape_html(doc.subject)}", doc.name)
	if settings().mail_on_create:
		mail_customer(
			doc,
			f"<p>Ihr Ticket <b>{escape_html(doc.name)}</b> ist bei uns eingegangen. Wir melden uns bei Ihnen.</p>",
		)


def on_update(doc, method=None):
	before = doc.get_doc_before_save()
	previous = before.sd_responsible if before else None
	if previous != doc.sd_responsible:
		if previous:
			cancel_assignment(doc.name, previous)
	if doc.sd_responsible and doc.sd_status != CLOSED:
		ensure_assignment(doc.name, doc.sd_responsible, doc.subject)

	if doc.sd_status == CLOSED and (not before or before.sd_status != CLOSED):
		stop_timers(doc.name)
		if before and settings().mail_on_close and not doc.flags.sd_portal_status:
			mail_customer(
				doc,
				f"<p>Ihr Ticket <b>{escape_html(doc.name)}</b> wurde geschlossen. "
				"Falls noch etwas offen ist, antworten Sie einfach, dann öffnen wir es wieder.</p>",
			)


def stop_timers(issue: str):
	"""Auf einem geschlossenen Ticket soll keine Uhr weiterlaufen."""
	from servicedesk.api.timer import finish

	for name in frappe.get_all(
		"Ticket Time Entry", {"issue": issue, "to_time": ["is", "not set"]}, pluck="name"
	):
		finish(frappe.get_doc("Ticket Time Entry", name))


def open_todos(issue: str, user: str) -> list[str]:
	return frappe.get_all(
		"ToDo",
		filters={
			"reference_type": "Issue",
			"reference_name": issue,
			"allocated_to": user,
			"status": "Open",
		},
		pluck="name",
	)


def ensure_assignment(issue: str, user: str, subject: str):
	if open_todos(issue, user):
		return
	todo = frappe.new_doc("ToDo")
	todo.update(
		{
			"allocated_to": user,
			"reference_type": "Issue",
			"reference_name": issue,
			"description": escape_html(subject),
			"priority": "Medium",
			"status": "Open",
			"date": nowdate(),
			"assigned_by": frappe.session.user,
		}
	)
	todo.flags.sd_sync = True
	todo.insert(ignore_permissions=True)
	notify([user], f"Ticket {issue} wurde dir zugewiesen: {escape_html(subject)}", issue)


def cancel_assignment(issue: str, user: str):
	for name in open_todos(issue, user):
		todo = frappe.get_doc("ToDo", name)
		todo.status = "Cancelled"
		todo.flags.sd_sync = True
		todo.save(ignore_permissions=True)


def todo_created(doc, method=None):
	"""Zuweisung über die Seitenleiste oder eine Zuweisungsregel macht die Person verantwortlich."""
	if doc.flags.sd_sync or doc.reference_type != "Issue" or not doc.reference_name or not doc.allocated_to:
		return
	issue = frappe.db.get_value("Issue", doc.reference_name, ["sd_responsible", "sd_status"], as_dict=True)
	if issue and not issue.sd_responsible:
		values = {"sd_responsible": doc.allocated_to}
		if issue.sd_status in (None, "", NEW):
			values["sd_status"] = ASSIGNED
		frappe.db.set_value("Issue", doc.reference_name, values)


def todo_updated(doc, method=None):
	if doc.flags.sd_sync or doc.reference_type != "Issue" or doc.status != "Cancelled":
		return
	issue = frappe.db.get_value("Issue", doc.reference_name, ["sd_responsible", "sd_status"], as_dict=True)
	if issue and issue.sd_responsible == doc.allocated_to:
		values = {"sd_responsible": None}
		if issue.sd_status == ASSIGNED:
			values["sd_status"] = NEW
		frappe.db.set_value("Issue", doc.reference_name, values)


def communication_updated(doc, method=None):
	"""Eine Kundenantwort öffnet das Ticket wieder und erreicht den Verantwortlichen.

	ERPNext ändert den Status dabei direkt in der Datenbank, der Issue-Hook läuft dann nicht.
	"""
	if (
		not doc.flags.in_insert
		or doc.reference_doctype != "Issue"
		or doc.sent_or_received != "Received"
		or doc.communication_type != "Communication"
	):
		return
	issue = frappe.db.get_value(
		"Issue",
		doc.reference_name,
		["name", "subject", "status", "sd_status", "sd_responsible"],
		as_dict=True,
	)
	if not issue:
		return
	if issue.sd_status == CLOSED and issue.status not in DONE:
		frappe.db.set_value(
			"Issue",
			issue.name,
			{"sd_status": open_state(issue.sd_responsible), "sd_closed_on": None},
		)
	if issue.sd_responsible:
		ensure_assignment(issue.name, issue.sd_responsible, issue.subject)
		notify(
			[issue.sd_responsible],
			f"Neue Nachricht zu {issue.name}: {escape_html(issue.subject)}",
			issue.name,
		)
