import re
from email.utils import parseaddr

import frappe
from frappe import _
from frappe.utils import add_to_date, escape_html, now_datetime, nowdate

from servicedesk import approval, checklists
from servicedesk.utils import (
	DONE,
	REPLY_MARKER,
	is_staff,
	mail_customer,
	notify,
	portal_users,
	settings,
	support_users,
)

NEW, ASSIGNED, WORKING, WAITING, CLOSED = STATES = (
	"Neu",
	"Zugewiesen",
	"In Bearbeitung",
	"Wartet auf Kunde",
	"Geschlossen",
)
# ERPNext-Status, der eine SLA anhält, wenn er dort unter "Pause SLA On" steht
HOLD = "On Hold"


def validate(doc, method=None):
	apply_portal_values(doc)
	find_customer(doc)
	validate_responsible(doc)
	validate_device(doc)
	validate_parent(doc)
	validate_merged(doc)
	sync_status(doc)
	approval.validate(doc)
	checklists.validate(doc)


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


def find_customer(doc):
	"""Tickets per E-Mail: ERPNext sucht nur in den Kontakten, wir auch bei den Portalzugängen."""
	if doc.customer or not doc.raised_by:
		return
	customers = frappe.get_all(
		"Portal User", {"user": doc.raised_by, "parenttype": "Customer"}, pluck="parent", limit=2
	)
	if len(customers) == 1:
		doc.customer = customers[0]
		doc.customer_name = frappe.db.get_value("Customer", doc.customer, "customer_name")


def validate_parent(doc):
	"""Eine Ebene genügt: viele Meldungen hängen an einem Hauptticket, z. B. einem Major Incident."""
	if not doc.sd_parent or not doc.has_value_changed("sd_parent"):
		return
	if doc.sd_parent == doc.name:
		frappe.throw(_("Ein Ticket kann nicht an sich selbst hängen."))
	above = frappe.db.get_value("Issue", doc.sd_parent, "sd_parent")
	if above:
		frappe.throw(_("{0} hängt selbst an {1}. Bitte dieses Ticket wählen.").format(doc.sd_parent, above))
	if not doc.is_new() and frappe.db.exists("Issue", {"sd_parent": doc.name}):
		frappe.throw(_("An diesem Ticket hängen bereits andere, es kann nicht selbst untergeordnet werden."))


def validate_merged(doc):
	if not doc.sd_merged_into or doc.is_new() or doc.has_value_changed("sd_merged_into"):
		return
	if doc.sd_status != CLOSED or doc.status not in DONE:
		frappe.throw(
			_("Dieses Ticket wurde mit {0} zusammengeführt. Bitte dort weiterarbeiten.").format(
				doc.sd_merged_into
			)
		)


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
		elif doc.status == HOLD:
			doc.sd_status = WAITING
		elif doc.sd_status == CLOSED or (doc.sd_status == WAITING and doc.status == "Open"):
			doc.sd_status = open_state(doc.sd_responsible)
	elif doc.sd_status == CLOSED:
		if doc.status not in DONE:
			doc.status = "Closed"
	elif doc.sd_status == WAITING:
		doc.status = HOLD
	elif doc.status in (*DONE, HOLD):
		if before:
			doc.status = "Open"
		else:
			doc.sd_status = WAITING if doc.status == HOLD else CLOSED

	if doc.sd_responsible and doc.sd_status == NEW:
		doc.sd_status = ASSIGNED
	elif not doc.sd_responsible and doc.sd_status == ASSIGNED:
		doc.sd_status = NEW

	if doc.sd_status != WAITING:
		doc.sd_waiting_since = doc.sd_reminded_on = None
	elif not doc.sd_waiting_since or not before or before.sd_status != WAITING:
		doc.sd_waiting_since, doc.sd_reminded_on = now_datetime(), None

	# ERPNext v15 merkt sich das Datum nur mit SLA, die Auswertung braucht es immer
	if doc.sd_status != CLOSED:
		doc.sd_closed_on = None
	elif not doc.sd_closed_on:
		doc.sd_closed_on = now_datetime()


def open_state(responsible) -> str:
	return ASSIGNED if responsible else NEW


def after_insert(doc, method=None):
	# Tickets per E-Mail meldet communication_updated, sobald die Nachricht selbst dazu gespeichert ist
	if doc.via_customer_portal or doc.sd_source:
		announce(doc)
	elif doc.flags.ignore_mandatory:
		# So legt der Mailempfang von Frappe Tickets an. Das Postfach selbst trägt ERPNext v15 nicht ein
		frappe.flags.sd_mail_ticket = doc.name


def announce(doc):
	if not doc.sd_responsible:
		who = f" von {escape_html(doc.customer_name or doc.raised_by)}" if not doc.sd_source else ""
		notify(
			support_users(),
			f"Neues Ticket {doc.name}{who}: {escape_html(doc.subject)}",
			doc.name,
			preview(doc.description),
		)
	if settings().mail_on_create and not doc.sd_source and may_confirm(doc.raised_by):
		mail_customer(
			doc,
			f"<p>Ihr Ticket <b>{escape_html(doc.name)}</b> ist bei uns eingegangen. "
			"Wir melden uns bei Ihnen. Ergänzungen schicken Sie einfach als Antwort auf diese E-Mail.</p>",
		)


def may_confirm(sender: str | None) -> bool:
	"""Keine Bestätigung an Automaten und keine Endlosschleife zwischen zwei antwortenden Postfächern."""
	local = (sender or "").split("@")[0].lower()
	if re.match(r"(mailer-daemon|postmaster|bounces?|no[-_.]?reply|do[-_.]?not[-_.]?reply)", local):
		return False
	recent = {"raised_by": sender, "creation": [">", add_to_date(now_datetime(), hours=-1)]}
	return frappe.db.count("Issue", recent) <= 5


def preview(html: str | None) -> str:
	text = frappe.utils.strip_html(html or "").strip()
	return (
		f"<blockquote>{escape_html(text[:600])}{' …' if len(text) > 600 else ''}</blockquote>" if text else ""
	)


def on_update(doc, method=None):
	before = doc.get_doc_before_save()
	previous = before.sd_responsible if before else None
	if previous != doc.sd_responsible:
		if previous:
			cancel_assignment(doc.name, previous)
	if doc.sd_responsible and doc.sd_status != CLOSED:
		ensure_assignment(doc.name, doc.sd_responsible, doc.subject)

	changed = not before or before.sd_status != doc.sd_status
	if changed and doc.sd_status in (CLOSED, WAITING):
		stop_timers(doc.name)
	# Hat der Kunde selbst umgestellt oder bekommt er ohnehin eine Antwort, wäre eine Statusmail doppelt
	if not before or not changed or doc.flags.sd_portal_status or doc.flags.sd_no_mail:
		return
	if doc.sd_status in STATUS_MAILS and settings().mail_on_status:
		mail_customer(doc, f"<p>{STATUS_MAILS[doc.sd_status].format(escape_html(doc.name))}</p>")
	if doc.sd_status == CLOSED:
		if settings().mail_on_close:
			mail_customer(
				doc,
				f"<p>Ihr Ticket <b>{escape_html(doc.name)}</b> wurde geschlossen. "
				"Falls noch etwas offen ist, antworten Sie einfach, dann öffnen wir es wieder.</p>",
			)


STATUS_MAILS = {
	WORKING: "Wir arbeiten jetzt an Ihrem Ticket <b>{0}</b>.",
	WAITING: "Bei Ihrem Ticket <b>{0}</b> warten wir auf eine Rückmeldung von Ihnen. "
	"Antworten Sie einfach auf diese E-Mail oder im Kundenportal.",
}


def stop_timers(issue: str):
	"""Auf einem geschlossenen oder wartenden Ticket soll keine Uhr weiterlaufen."""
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


def get_participants(issue) -> set[str]:
	"""Alle Adressen, die beim Ticket für den Kunden sprechen."""
	emails = {issue.raised_by} if not is_staff(issue.raised_by) else set()
	if issue.contact:
		emails |= set(frappe.get_all("Contact Email", {"parent": issue.contact}, pluck="email_id"))
	emails |= set(portal_users(issue.customer))
	return {e.strip().lower() for e in emails if e}


def communication_before_insert(doc, method=None):
	"""Hat das Mailprogramm den Bezug zur Vorgängermail verloren, zählt die Ticketnummer im Betreff.

	Frappe hat in dem Fall gerade ein neues Ticket angelegt. Es wird wieder entfernt, die Antwort kommt an
	das richtige. Nur wer am Ticket beteiligt ist, kann sich so anhängen.
	"""
	from servicedesk.merge import target_of

	if doc.reference_doctype != "Issue" or not doc.reference_name:
		return
	doc.reference_name = target_of(doc.reference_name)
	if not doc.flags.in_receive:
		return
	match = re.search(r"\(#([^()#]+)\)\s*$", doc.subject or "")
	target = match and match.group(1).strip()
	if not target or target == doc.reference_name or not frappe.db.exists("Issue", target):
		return
	target = target_of(target)
	fresh = doc.reference_name
	if target == fresh:
		return
	if frappe.db.exists("Communication", {"reference_doctype": "Issue", "reference_name": fresh}):
		return
	sender = (parseaddr(doc.sender or "")[1] or "").lower()
	if sender not in get_participants(frappe.get_doc("Issue", target)) and not is_staff(sender):
		return
	doc.reference_name = target
	frappe.delete_doc("Issue", fresh, force=True, ignore_permissions=True, delete_permanently=True)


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

	if doc.flags.in_receive and frappe.flags.sd_mail_ticket == issue.name:
		frappe.flags.sd_mail_ticket = None
		full = frappe.get_doc("Issue", issue.name)
		full.description = full.description or doc.content
		announce(full)
		return

	if is_staff(parseaddr(doc.sender or "")[1]):
		# Mail eines Technikers ans Ticket: interne Notiz, kein Grund zum Wiederöffnen
		if issue.sd_status in (CLOSED, WAITING):
			status = "Closed" if issue.sd_status == CLOSED else HOLD
			frappe.db.set_value("Issue", issue.name, "status", status, update_modified=False)
	elif issue.sd_status in (CLOSED, WAITING) and issue.status == "Open":
		frappe.db.set_value(
			"Issue",
			issue.name,
			{
				"sd_status": open_state(issue.sd_responsible),
				"sd_closed_on": None,
				"sd_waiting_since": None,
				"sd_reminded_on": None,
			},
		)
	if issue.sd_responsible:
		ensure_assignment(issue.name, issue.sd_responsible, issue.subject)
	sender = escape_html(doc.sender_full_name or doc.sender or "")
	notify(
		[issue.sd_responsible] if issue.sd_responsible else support_users(),
		f"Neue Nachricht von {sender} zu {issue.name}: {escape_html(issue.subject)}",
		issue.name,
		preview(cut_quote(doc.content)),
	)


def cut_quote(html: str | None) -> str:
	"""Schneidet das Zitat unserer eigenen Mail aus einer E-Mail-Antwort."""
	html = html or ""
	position = html.find(REPLY_MARKER)
	return html[:position] if position > 0 else html
