"""Wiederkehrende Tickets, z. B. monatliche Wartung."""

import frappe
from frappe.utils import add_days, add_months, getdate, nowdate

from servicedesk import checklists
from servicedesk.events.issue import CLOSED

MONTHS = {"Monatlich": 1, "Quartalsweise": 3, "Halbjährlich": 6, "Jährlich": 12}


def next_after(start, frequency: str, day):
	"""Erster Termin nach dem Tag. Gerechnet ab dem Startdatum, damit der 31. nicht zum 28. wandert."""
	start, day = getdate(start), getdate(day)
	if start > day:
		return start
	if frequency in MONTHS:
		step = MONTHS[frequency]
		count = ((day.year - start.year) * 12 + day.month - start.month) // step
		while getdate(add_months(start, count * step)) <= day:
			count += 1
		return getdate(add_months(start, count * step))
	step = 7 if frequency == "Wöchentlich" else 1
	return add_days(start, ((day - start).days // step + 1) * step)


def create_due():
	today = getdate(nowdate())
	for name in frappe.get_all(
		"Servicedesk Recurring Ticket", {"active": 1, "next_date": ["<=", today]}, pluck="name"
	):
		frappe.db.savepoint("sd_recurring")
		try:
			run(frappe.get_doc("Servicedesk Recurring Ticket", name), today)
		except Exception:
			frappe.db.rollback(save_point="sd_recurring")
			frappe.log_error(title=f"Servicedesk: Wiederkehrendes Ticket {name} fehlgeschlagen")


def run(doc, today):
	if doc.end_date and getdate(doc.next_date) > getdate(doc.end_date):
		doc.db_set("active", 0)
		return
	still_open = (
		doc.skip_if_open
		and doc.last_issue
		and frappe.db.get_value("Issue", doc.last_issue, "sd_status") not in (None, CLOSED)
	)
	if not still_open:
		doc.db_set("last_issue", create(doc))
	# Stand der Server still, gibt es ein Ticket und nicht eines je versäumtem Termin
	doc.db_set("next_date", next_after(doc.start_date, doc.frequency, today))


def create(doc) -> str:
	return make_ticket(
		"Wiederkehrend",
		subject=doc.subject,
		customer=doc.customer,
		issue_type=doc.issue_type,
		priority=doc.priority,
		description=doc.description,
		sd_responsible=doc.responsible,
		sd_device=doc.device,
		sd_internal=doc.internal,
		checklist=doc.checklist,
	)


def make_ticket(source: str, checklist: str | None = None, **values) -> str:
	issue = frappe.new_doc("Issue")
	issue.update({**values, "sd_source": source})
	if checklist:
		checklists.fill(issue, checklist)
	issue.insert(ignore_permissions=True)
	return issue.name
