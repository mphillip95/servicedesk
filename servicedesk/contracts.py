"""Wartungsverträge: Zeiten zehren zuerst vom Stundenkontingent, nur der Rest wird verrechnet."""

import frappe
from frappe.utils import add_days, add_months, cint, escape_html, flt, get_first_day, get_last_day, getdate

from servicedesk.utils import support_users

MONTHS = {"Monat": 1, "Quartal": 3, "Jahr": 12}


def find(customer: str | None, day, issue_type: str | None = None):
	if not customer:
		return None
	day = getdate(day)
	for name in frappe.get_all(
		"Servicedesk Contract",
		filters=[["customer", "=", customer], ["active", "=", 1], ["start_date", "<=", day]],
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", day]],
		pluck="name",
		order_by="start_date asc, creation asc",
	):
		contract = frappe.get_cached_doc("Servicedesk Contract", name)
		types = [t.issue_type for t in contract.issue_types]
		if not types or issue_type in types:
			return contract
	return None


def get_period(contract, day):
	"""Kalenderzeitraum, in den der Tag fällt."""
	day = getdate(day)
	months = MONTHS.get(contract.period)
	if not months:
		return getdate(contract.start_date), getdate(contract.end_date) if contract.end_date else None
	first = get_first_day(day.replace(day=1, month=(day.month - 1) // months * months + 1))
	return getdate(first), getdate(get_last_day(add_months(first, months - 1)))


def used(contract, start, end, exclude: str | None = None) -> float:
	filters = [
		["contract", "=", contract.name],
		["from_time", ">=", start],
		["to_time", "is", "set"],
		["name", "!=", exclude or ""],
	]
	if end:
		filters.append(["from_time", "<", add_days(end, 1)])
	return sum(
		flt(h)
		for h in frappe.get_all("Ticket Time Entry", filters, pluck="contract_hours", limit_page_length=0)
	)


def status(contract, day, exclude: str | None = None) -> frappe._dict:
	start, end = get_period(contract, day)
	carried = 0.0
	if contract.carry_over and contract.period in MONTHS:
		prev_start, prev_end = get_period(contract, add_days(start, -1))
		if prev_end >= getdate(contract.start_date):
			carried = max(0.0, flt(contract.included_hours) - used(contract, prev_start, prev_end))
	total = flt(contract.included_hours) + carried
	spent = used(contract, start, end, exclude)
	return frappe._dict(
		name=contract.name,
		title=contract.title,
		period=contract.period,
		start=start,
		end=end,
		included=flt(contract.included_hours),
		carried=flt(carried, 2),
		total=total,
		used=spent,
		remaining=max(0.0, total - spent),
		percent=round(spent / total * 100) if total else 0,
	)


def apply(entry):
	"""Teilt die verrechenbaren Stunden eines Zeiteintrags in Vertrag und Rest auf."""
	entry.contract, entry.contract_hours = None, 0
	if not entry.is_billable:
		return
	contract = find(entry.customer, entry.from_time, frappe.db.get_value("Issue", entry.issue, "issue_type"))
	if not contract:
		return
	# Zwei Techniker, die gleichzeitig stoppen, dürfen das Kontingent nicht doppelt verbrauchen
	frappe.db.get_value("Servicedesk Contract", contract.name, "name", for_update=True)
	covered = min(
		flt(entry.billing_hours, 4), flt(status(contract, entry.from_time, exclude=entry.name).remaining, 4)
	)
	entry.contract = contract.name
	entry.contract_hours = covered
	entry.billing_hours = flt(flt(entry.billing_hours) - covered, 4)


def warn(name: str, day):
	"""Meldet je Zeitraum einmal die Warnschwelle und einmal das aufgebrauchte Kontingent."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	contract = frappe.get_doc("Servicedesk Contract", name)
	state = status(contract, day)
	limit = cint(contract.warn_percent)
	level = 100 if state.percent >= 100 else limit if limit and state.percent >= limit else 0
	if not level or not state.total:
		return
	last_start, _sep, last_level = (contract.last_warning or "").partition("|")
	if last_start == str(state.start) and cint(last_level) >= level:
		return
	frappe.db.set_value(
		"Servicedesk Contract", name, "last_warning", f"{state.start}|{level}", update_modified=False
	)
	users = support_users()
	if users:
		enqueue_create_notification(
			users,
			{
				"type": "Alert",
				"document_type": "Servicedesk Contract",
				"document_name": name,
				"subject": f"{escape_html(contract.title)}: {state.percent} % des Stundenkontingents verbraucht",
				"from_user": frappe.session.user,
			},
		)


def redistribute(contract, day) -> int:
	"""Verteilt das Kontingent eines Zeitraums neu nach Datum. Gebuchte Zeiten bleiben, wie sie sind."""
	from servicedesk.timesheet import is_booked

	start, end = get_period(contract, day)
	filters = [
		["customer", "=", contract.customer],
		["from_time", ">=", max(start, getdate(contract.start_date))],
		["to_time", "is", "set"],
	]
	if end:
		filters.append(["from_time", "<", add_days(end, 1)])
	rows = [
		r.name
		for r in frappe.get_all(
			"Ticket Time Entry", filters, ["name", "timesheet"], order_by="from_time asc", limit_page_length=0
		)
		if not is_booked(r.timesheet)
	]
	for name in rows:
		frappe.db.set_value("Ticket Time Entry", name, "contract_hours", 0, update_modified=False)
	for name in rows:
		entry = frappe.get_doc("Ticket Time Entry", name)
		entry.flags.ignore_permissions = True
		entry.save()
	return len(rows)
