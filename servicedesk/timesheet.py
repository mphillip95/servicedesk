"""Abgleich zwischen Ticket-Zeiteinträgen und ERPNext-Timesheets in beide Richtungen."""

import frappe
from frappe.utils import (
	add_days,
	cint,
	flt,
	get_datetime,
	get_first_day,
	get_last_day,
	getdate,
	strip_html,
)

from servicedesk.utils import settings


def is_booked(timesheet: str | None) -> bool:
	return bool(timesheet) and frappe.db.get_value("Timesheet", timesheet, "docstatus") == 1


def push_to_timesheet(entry):
	"""Überträgt den Eintrag. Scheitert das, bleibt die Zeit am Ticket erhalten und der Grund wird vermerkt."""
	if not settings().create_timesheets:
		return
	frappe.db.savepoint("sd_timesheet")
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		values = {"timesheet": write_row(entry), "sync_error": None}
	except Exception as e:
		frappe.db.rollback(save_point="sd_timesheet")
		frappe.log_error(title="Servicedesk: Übertragung ins Timesheet fehlgeschlagen")
		values = {"sync_error": strip_html(str(e)) or type(e).__name__}
	finally:
		frappe.flags.mute_messages = muted
	entry.db_set(values, update_modified=False)


def write_row(entry) -> str:
	sheet = get_timesheet(entry)
	old = next((r for r in sheet.time_logs if r.sd_time_entry == entry.name), None)
	issue = frappe.db.get_value("Issue", entry.issue, ["subject", "project"], as_dict=True)
	billable = cint(entry.is_billable and flt(entry.billing_hours) > 0)
	contract = f" [im Vertrag: {flt(entry.contract_hours, 2)} Std.]" if flt(entry.contract_hours) else ""
	row = {
		"activity_type": entry.activity_type,
		"from_time": entry.from_time,
		"to_time": entry.to_time,
		"hours": entry.hours,
		# Ganz vom Vertrag gedeckt heißt hier nicht verrechenbar, sonst setzt ERPNext die vollen Stunden ein
		"is_billable": billable,
		"billing_hours": entry.billing_hours,
		"project": issue.project,
		"description": f"{entry.issue} {issue.subject}"
		+ (f": {entry.description}" if entry.description else "")
		+ contract,
		"sd_issue": entry.issue,
		"sd_time_entry": entry.name,
	}
	if old:
		# Von Hand angepasste Sätze bleiben erhalten, solange die Tätigkeit dieselbe ist
		if old.activity_type == entry.activity_type:
			row["costing_rate"] = old.costing_rate
			if billable and old.is_billable:
				row["billing_rate"] = old.billing_rate
		# Neue Zeile statt Änderung: ERPNext verwirft sonst die gerundeten verrechenbaren Stunden
		sheet.remove(old)
	sheet.append("time_logs", row)
	save(sheet)
	return sheet.name


def save(sheet):
	sheet.flags.ignore_permissions = True
	sheet.flags.sd_syncing = True
	sheet.save()


def get_timesheet(entry):
	if entry.timesheet and frappe.db.get_value("Timesheet", entry.timesheet, "docstatus") == 0:
		return frappe.get_doc("Timesheet", entry.timesheet)

	company = (
		frappe.db.get_value("Issue", entry.issue, "company")
		or (entry.employee and frappe.db.get_value("Employee", entry.employee, "company"))
		or frappe.defaults.get_global_default("company")
	)
	start, end = get_period(entry.from_time)
	filters = {
		"docstatus": 0,
		"sd_auto": 1,
		"company": company,
		"customer": entry.customer or ["is", "not set"],
		"parent_project": ["is", "not set"],
		"start_date": ["between", [start, end]],
	}
	if entry.employee:
		filters["employee"] = entry.employee
	else:
		filters.update({"employee": ["is", "not set"], "owner": entry.user})
	name = frappe.db.get_value("Timesheet", filters, "name", order_by="creation desc")
	if name:
		return frappe.get_doc("Timesheet", name)

	sheet = frappe.new_doc("Timesheet")
	sheet.update(
		{
			"company": company,
			"customer": entry.customer,
			"employee": entry.employee,
			"currency": frappe.get_cached_value("Company", company, "default_currency") if company else None,
			"sd_auto": 1,
			"owner": entry.user,
		}
	)
	return sheet


def get_period(moment):
	day = getdate(moment)
	period = settings().timesheet_period
	if period == "Tag":
		return day, day
	if period == "Woche":
		monday = add_days(day, -day.weekday())
		return monday, add_days(monday, 6)
	return get_first_day(day), get_last_day(day)


def remove_from_timesheet(entry):
	if not entry.timesheet or frappe.db.get_value("Timesheet", entry.timesheet, "docstatus") != 0:
		return
	sheet = frappe.get_doc("Timesheet", entry.timesheet)
	rows = [r for r in sheet.time_logs if r.sd_time_entry == entry.name]
	if not rows:
		return
	if len(rows) == len(sheet.time_logs):
		frappe.delete_doc("Timesheet", sheet.name, ignore_permissions=True)
		return
	for row in rows:
		sheet.remove(row)
	save(sheet)


def update_issue_totals(issue: str):
	entries = frappe.get_all(
		"Ticket Time Entry", {"issue": issue, "to_time": ["is", "set"]}, ["hours", "billing_hours"]
	)
	frappe.db.set_value(
		"Issue",
		issue,
		{
			"sd_total_hours": sum(flt(e.hours) for e in entries),
			"sd_billable_hours": sum(flt(e.billing_hours) for e in entries),
		},
		update_modified=False,
	)


# --- Timesheet -> Ticket ---


def validate_timesheet(doc, method=None):
	"""Ein Zeiteintrag gehört zu höchstens einem Timesheet, auch wenn jemand das Timesheet dupliziert."""
	for row in doc.time_logs:
		if not row.sd_time_entry:
			continue
		current = frappe.db.get_value(
			"Ticket Time Entry", row.sd_time_entry, ["name", "timesheet"], as_dict=True
		)
		if not current or (
			current.timesheet
			and current.timesheet != doc.name
			and frappe.db.get_value("Timesheet", current.timesheet, "docstatus") in (0, 1)
		):
			row.sd_time_entry = None


def pull_from_timesheet(doc, method=None):
	"""Übernimmt Änderungen, die direkt im Timesheet gemacht wurden, in die Zeiteinträge am Ticket."""
	if doc.flags.sd_syncing:
		return
	issues, linked = set(), []
	for row in doc.time_logs:
		if not row.sd_time_entry:
			continue
		linked.append(row.sd_time_entry)
		entry = frappe.db.get_value(
			"Ticket Time Entry", row.sd_time_entry, ["hours", "contract_hours"], as_dict=True
		)
		covered = flt(entry.contract_hours) if entry else 0
		if entry and abs(flt(entry.hours) - flt(row.hours)) > 0.001:
			covered = min(covered, flt(row.hours))
		issues.add(row.sd_issue)
		frappe.db.set_value(
			"Ticket Time Entry",
			row.sd_time_entry,
			{
				"timesheet": doc.name,
				"from_time": get_datetime(row.from_time),
				"to_time": get_datetime(row.to_time),
				"hours": flt(row.hours),
				"billing_hours": flt(row.billing_hours) if row.is_billable else 0,
				"is_billable": cint(row.is_billable or covered > 0),
				"contract_hours": covered,
				"activity_type": row.activity_type,
				"sync_error": None,
			},
			update_modified=False,
		)
	for entry in frappe.get_all("Ticket Time Entry", {"timesheet": doc.name}, ["name", "issue"]):
		if entry.name not in linked:
			release(entry.name, "Zeile wurde im Timesheet entfernt")
	for issue in filter(None, issues):
		update_issue_totals(issue)


def release_entries(doc, method=None):
	for name in frappe.get_all("Ticket Time Entry", {"timesheet": doc.name}, pluck="name"):
		release(name, f"Timesheet {doc.name} wurde storniert oder gelöscht")


def release(name: str, reason: str):
	frappe.db.set_value(
		"Ticket Time Entry", name, {"timesheet": None, "sync_error": reason}, update_modified=False
	)
