"""Tickets, die auf den Kunden warten: einmal erinnern, später automatisch schließen."""

import frappe
from frappe.utils import add_to_date, cint, escape_html, now_datetime

from servicedesk import approval
from servicedesk.events.issue import CLOSED, WAITING
from servicedesk.utils import mail_customer, settings


def run():
	conf = settings()
	remind, close = cint(conf.remind_days), cint(conf.close_days)
	if not remind:
		return
	now = now_datetime()
	# Frappe zählt leere Datumsfelder bei "<=" mit, deshalb steht überall auch "is set"
	waiting = [["sd_status", "=", WAITING], ["sd_internal", "=", 0], ["sd_waiting_since", "is", "set"]]
	for name in frappe.get_all(
		"Issue",
		[
			*waiting,
			["sd_reminded_on", "is", "not set"],
			["sd_waiting_since", "<=", add_to_date(now, days=-remind)],
		],
		pluck="name",
	):
		guarded(name, send_reminder, close)
	if not close:
		return
	# Zwischen Erinnerung und Schließen liegt immer die volle Frist, auch wenn die Erinnerung verspätet ging
	reminded_before = add_to_date(now, days=-max(1, close - remind))
	for name in frappe.get_all(
		"Issue",
		[
			*waiting,
			["sd_reminded_on", "is", "set"],
			["sd_reminded_on", "<=", reminded_before],
			["sd_approval", "!=", approval.PENDING],
		],
		pluck="name",
	):
		guarded(name, close_ticket)


def guarded(name: str, action, *args):
	frappe.db.savepoint("sd_followup")
	try:
		action(frappe.get_doc("Issue", name), *args)
	except Exception:
		frappe.db.rollback(save_point="sd_followup")
		frappe.log_error(title=f"Servicedesk: Erinnerung zu {name} fehlgeschlagen")


def send_reminder(issue, close: int):
	pending = issue.sd_approval == approval.PENDING
	days = max(1, close - cint(settings().remind_days))
	text = (
		"fehlt uns noch Ihre Freigabe. Sie können im Kundenportal freigeben oder ablehnen."
		if pending
		else "warten wir noch auf Ihre Rückmeldung. Antworten Sie einfach auf diese E-Mail oder im Kundenportal."
	)
	hint = (
		f"<p>Hören wir in den nächsten {days} Tagen nichts von Ihnen, schließen wir das Ticket. "
		"Mit einer Antwort öffnen Sie es jederzeit wieder.</p>"
		if close and not pending
		else ""
	)
	error = mail_customer(issue, f"<p>zu Ihrem Ticket <b>{escape_html(issue.name)}</b> {text}</p>{hint}")
	if error:
		# Ohne zugestellte Erinnerung wird auch nicht geschlossen. Morgen folgt der nächste Versuch
		return
	issue.db_set("sd_reminded_on", now_datetime(), update_modified=False)
	issue.add_comment("Info", "Kunde automatisch erinnert")


def close_ticket(issue):
	issue.sd_status = CLOSED
	issue.flags.sd_no_mail = True
	issue.save(ignore_permissions=True)
	issue.add_comment("Info", "Automatisch geschlossen, weil keine Rückmeldung kam")
	mail_customer(
		issue,
		f"<p>wir haben zu Ihrem Ticket <b>{escape_html(issue.name)}</b> nichts mehr gehört und es deshalb "
		"geschlossen. Ist noch etwas offen? Mit einer Antwort öffnen Sie es wieder.</p>",
	)
