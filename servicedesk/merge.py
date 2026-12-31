"""Doppelte Meldungen zusammenführen: Nachrichten, Dateien und Zeiten wandern ins Zielticket."""

import frappe
from frappe import _
from frappe.model.naming import set_new_name
from frappe.utils import escape_html

from servicedesk.events.issue import CLOSED
from servicedesk.timesheet import update_issue_totals
from servicedesk.utils import mail_customer, settings


def target_of(name: str | None) -> str | None:
	"""Folgt der Kette, falls ein Zielticket später selbst zusammengeführt wurde."""
	seen = set()
	while name and name not in seen:
		seen.add(name)
		following = frappe.db.get_value("Issue", name, "sd_merged_into")
		if not following:
			break
		name = following
	return name


def check(source, target):
	if source.name == target.name:
		frappe.throw(_("Bitte ein anderes Ticket wählen."))
	if not source.customer or source.customer != target.customer:
		# Sonst bekäme ein Kunde die Nachrichten eines anderen zu sehen
		frappe.throw(_("Zusammenführen geht nur bei Tickets desselben Kunden."))
	if source.sd_merged_into or target.sd_merged_into:
		frappe.throw(_("Eines der Tickets wurde bereits zusammengeführt."))
	if bool(source.sd_internal) != bool(target.sd_internal):
		frappe.throw(_("Ein verborgenes und ein sichtbares Ticket lassen sich nicht zusammenführen."))
	if frappe.db.exists("Issue", {"sd_parent": source.name}):
		frappe.throw(_("An {0} hängen andere Tickets. Bitte diese zuerst umhängen.").format(source.name))
	if frappe.db.exists("Ticket Time Entry", {"issue": source.name, "to_time": ["is", "not set"]}):
		frappe.throw(_("Auf {0} läuft noch eine Uhr. Bitte zuerst stoppen.").format(source.name))


@frappe.whitelist(methods=["POST"])
def merge(issue: str, target: str) -> str:
	source, goal = frappe.get_doc("Issue", issue), frappe.get_doc("Issue", target)
	source.check_permission("write")
	goal.check_permission("write")
	check(source, goal)

	def move(doctype, link, extra=None, **values):
		for name in frappe.get_all(doctype, {link: source.name, **(extra or {})}, pluck="name"):
			frappe.db.set_value(doctype, name, {link: goal.name, **values}, update_modified=False)

	on_issue = {"reference_doctype": "Issue"}
	# Die Beschreibung des Kunden steht bei Portaltickets nur am Ticket selbst
	if frappe.utils.strip_html(source.description or "").strip():
		first = frappe.get_all(
			"Communication",
			{**on_issue, "reference_name": source.name, "communication_type": "Communication"},
			["content"],
			order_by="creation asc",
			limit=1,
		)
		plain = frappe.utils.strip_html(source.description).strip()
		if not first or frappe.utils.strip_html(first[0].content or "").strip() != plain:
			comm = frappe.new_doc("Communication")
			comm.update(
				{
					"communication_type": "Communication",
					"communication_medium": "Other",
					"sent_or_received": "Received",
					"subject": source.subject,
					"sender": source.raised_by,
					"content": source.description,
					**on_issue,
					"reference_name": goal.name,
				}
			)
			# Ohne Hooks: eine alte Nachricht soll das Ziel weder wieder öffnen noch jemanden benachrichtigen
			comm.creation = comm.modified = source.creation
			comm.owner = source.owner
			set_new_name(comm)
			comm.db_insert()
	move("Communication", "reference_name", on_issue)
	move("Comment", "reference_name", {**on_issue, "comment_type": "Comment"})
	# Antworten auf früher verschickte Mails finden über die Warteschlange ihr Ticket
	move("Email Queue", "reference_name", on_issue)
	move("File", "attached_to_name", {"attached_to_doctype": "Issue"})
	move("Servicedesk Appointment", "issue")
	move("Servicedesk RMM Alert", "issue")
	move("Ticket Time Entry", "issue", subject=goal.subject)
	move("Timesheet Detail", "sd_issue")
	for name in (source.name, goal.name):
		update_issue_totals(name)

	source.reload()
	source.sd_merged_into = goal.name
	source.sd_status = CLOSED
	source.flags.sd_no_mail = True
	source.save()
	goal.add_comment("Info", _("{0} wurde hier zusammengeführt").format(source.name))
	if settings().mail_on_close:
		mail_customer(
			frappe.get_doc("Issue", goal.name),
			f"<p>wir haben Ihr Ticket <b>{escape_html(source.name)}</b> mit <b>{escape_html(goal.name)}</b> "
			"zusammengeführt, weil es um dasselbe geht. Alles Weitere finden Sie dort.</p>",
		)
	return goal.name
