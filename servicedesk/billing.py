"""Rechnungsentwurf aus Zeiten, Vertragsgebühren und Material. Gebucht wird die Rechnung immer von Hand."""

import frappe
from frappe import _
from frappe.utils import add_days, escape_html, flt, formatdate, get_datetime, getdate

from servicedesk import contracts
from servicedesk.utils import settings

DONE = "Erledigt"


def allowed():
	frappe.has_permission("Sales Invoice", "create", throw=True)
	frappe.has_permission("Timesheet", "submit", throw=True)


def already_invoiced(field: str, **filters) -> set[str]:
	"""Auch Entwürfe zählen. Wird die Rechnung gelöscht oder storniert, ist der Posten wieder offen."""
	return {
		str(v)
		for v in frappe.get_all(
			"Sales Invoice Item",
			{field: ["is", "set"], "docstatus": ["<", 2], **filters},
			pluck=field,
			limit_page_length=0,
		)
	}


def get_drafts(customer: str, company: str, to_date) -> list[dict]:
	return frappe.get_all(
		"Timesheet",
		{"customer": customer, "company": company, "docstatus": 0, "sd_auto": 1, "end_date": ["<=", to_date]},
		["name", "employee_name", "start_date", "end_date", "total_billable_hours", "total_billable_amount"],
		order_by="start_date asc",
	)


def get_time_rows(customer: str, company: str, to_date) -> list[dict]:
	sheets = frappe.get_all(
		"Timesheet",
		{"customer": customer, "company": company, "docstatus": 1},
		pluck="name",
		limit_page_length=0,
	)
	if not sheets:
		return []
	in_drafts = set(
		frappe.get_all(
			"Sales Invoice Timesheet",
			{"docstatus": 0, "time_sheet": ["in", sheets]},
			pluck="timesheet_detail",
			limit_page_length=0,
		)
	)
	rows = frappe.get_all(
		"Timesheet Detail",
		{
			"parent": ["in", sheets],
			"parenttype": "Timesheet",
			"is_billable": 1,
			"billing_hours": [">", 0],
			"sales_invoice": ["is", "not set"],
			"from_time": ["<", get_datetime(add_days(to_date, 1))],
		},
		[
			*("name", "parent", "from_time", "to_time", "activity_type", "description", "project"),
			*("billing_hours", "billing_rate", "billing_amount", "sd_issue"),
		],
		order_by="from_time asc",
		limit_page_length=0,
	)
	return [r for r in rows if r.name not in in_drafts]


def get_fees(customer: str, to_date) -> list[dict]:
	"""Gebühren werden zu Beginn des Zeitraums fällig."""
	to_date, rows = getdate(to_date), []
	for name in frappe.get_all(
		"Servicedesk Contract", {"customer": customer, "active": 1, "fee": [">", 0]}, pluck="name"
	):
		contract = frappe.get_doc("Servicedesk Contract", name)
		if not contract.fee_item or not contract.fee_from:
			continue
		done = already_invoiced("sd_period", sd_contract=name)
		last = min(to_date, getdate(contract.end_date or to_date))
		day = max(getdate(contract.fee_from), getdate(contract.start_date))
		while day <= last:
			start, end = contracts.get_period(contract, day)
			begins = max(start, getdate(contract.start_date))
			if begins >= getdate(contract.fee_from) and str(start) not in done:
				rows.append(
					frappe._dict(
						contract=name,
						title=contract.title,
						item=contract.fee_item,
						fee=flt(contract.fee),
						start=start,
						end=end,
					)
				)
			if not end or contract.period not in contracts.MONTHS:
				break
			day = getdate(add_days(end, 1))
	return rows


def get_materials(customer: str, to_date) -> list[dict]:
	visits = frappe.get_all(
		"Servicedesk Appointment",
		{"customer": customer, "status": DONE, "starts_on": ["<", get_datetime(add_days(to_date, 1))]},
		["name", "issue", "starts_on"],
	)
	if not visits:
		return []
	by_name, done = {v.name: v for v in visits}, already_invoiced("sd_material")
	rows = frappe.get_all(
		"Servicedesk Material",
		{"parent": ["in", list(by_name)], "parenttype": "Servicedesk Appointment"},
		["name", "parent", "item_code", "qty", "rate", "note"],
		order_by="parent asc, idx asc",
	)
	return [frappe._dict(r, visit=by_name[r.parent]) for r in rows if r.name not in done]


def default_company(customer: str) -> str | None:
	return (
		frappe.db.get_value("Issue", {"customer": customer, "company": ["is", "set"]}, "company")
		or frappe.defaults.get_user_default("Company")
		or frappe.defaults.get_global_default("company")
	)


@frappe.whitelist(methods=["GET"])
def preview(customer: str, to_date: str, company: str | None = None) -> dict:
	allowed()
	frappe.get_doc("Customer", customer).check_permission("read")
	company = company or default_company(customer)
	drafts = get_drafts(customer, company, to_date)
	rows = get_time_rows(customer, company, to_date)
	fees, materials = get_fees(customer, to_date), get_materials(customer, to_date)
	lost = frappe.db.count(
		"Ticket Time Entry",
		{
			"customer": customer,
			"billing_hours": [">", 0],
			"sync_error": ["is", "set"],
			"timesheet": ["is", "not set"],
		},
	)
	return {
		"company": company,
		"drafts": drafts,
		"hours": sum(flt(r.billing_hours) for r in rows) + sum(flt(d.total_billable_hours) for d in drafts),
		"amount": sum(flt(r.billing_amount) for r in rows)
		+ sum(flt(d.total_billable_amount) for d in drafts),
		"fees": fees,
		"materials": len(materials),
		"not_transferred": lost,
	}


@frappe.whitelist(methods=["POST"])
def create_invoice(customer: str, to_date: str, company: str | None = None) -> str:
	"""Bucht die Timesheet-Entwürfe bis zum Stichtag und legt einen Rechnungsentwurf an."""
	allowed()
	frappe.get_doc("Customer", customer).check_permission("read")
	# Zwei gleichzeitige Klicks sollen nicht zwei Rechnungen ergeben
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	company = company or default_company(customer)
	for draft in get_drafts(customer, company, to_date):
		frappe.get_doc("Timesheet", draft.name).submit()

	invoice = frappe.new_doc("Sales Invoice")
	invoice.update({"customer": customer, "company": company})
	add_times(invoice, get_time_rows(customer, company, to_date))
	for row in get_fees(customer, to_date):
		span = formatdate(row.start, "dd.MM.yyyy") + (
			f" bis {formatdate(row.end, 'dd.MM.yyyy')}" if row.end else ""
		)
		invoice.append(
			"items",
			{
				"item_code": row.item,
				"qty": 1,
				"rate": row.fee,
				"description": f"{escape_html(row.title)}, {span}",
				"sd_contract": row.contract,
				"sd_period": row.start,
			},
		)
	for row in get_materials(customer, to_date):
		item = {"item_code": row.item_code, "qty": row.qty, "sd_material": row.name}
		if flt(row.rate):
			item["rate"] = row.rate
		item["description"] = " ".join(
			filter(
				None,
				[
					escape_html(frappe.db.get_value("Item", row.item_code, "item_name")),
					escape_html(row.note or ""),
					f"({row.visit.issue}, {formatdate(row.visit.starts_on, 'dd.MM.yyyy')})",
				],
			)
		)
		invoice.append("items", item)
	if not invoice.get("items"):
		frappe.throw(_("Bis zu diesem Datum ist nichts mehr abzurechnen."))
	invoice.run_method("set_missing_values")
	invoice.insert()
	return invoice.name


def add_times(invoice, rows: list):
	if not rows:
		return
	item = settings().billing_item
	if not item:
		frappe.throw(
			_("Bitte in den Servicedesk-Einstellungen unter Abrechnung den Artikel für Arbeitszeit wählen.")
		)
	groups = {}
	for row in rows:
		groups.setdefault((row.activity_type, flt(row.billing_rate)), []).append(row)
		invoice.append(
			"timesheets",
			{
				"time_sheet": row.parent,
				"timesheet_detail": row.name,
				"activity_type": row.activity_type,
				"description": row.description,
				"from_time": row.from_time,
				"to_time": row.to_time,
				"billing_hours": row.billing_hours,
				"billing_amount": row.billing_amount,
			},
		)
	for (activity, rate), entries in groups.items():
		tickets = {}
		for entry in entries:
			tickets[entry.sd_issue] = tickets.get(entry.sd_issue, 0) + flt(entry.billing_hours)
		lines = [
			f"{escape_html(name)} {escape_html(frappe.db.get_value('Issue', name, 'subject') or '')}: "
			f"{flt(hours, 2):.2f} Std."
			for name, hours in tickets.items()
			if name
		]
		line = {
			"item_code": item,
			"qty": flt(sum(flt(e.billing_hours) for e in entries), 3),
			"description": "<br>".join([escape_html(activity or _("Arbeitszeit")), *lines]),
		}
		if rate:
			line["rate"] = rate
		invoice.append("items", line)
