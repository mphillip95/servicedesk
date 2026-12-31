"""Zahlen für die Übersichtsseite."""

import frappe
from frappe.utils import add_days, add_to_date, flt, getdate, now_datetime, nowdate

from servicedesk import contracts
from servicedesk.events.issue import CLOSED, WAITING

OPEN = {"sd_status": ["!=", CLOSED]}
WEEKS = 8


@frappe.whitelist(methods=["GET"])
def load() -> dict:
	frappe.has_permission("Issue", "read", throw=True)
	now, today = now_datetime(), getdate(nowdate())
	# Ohne "is set" zählt Frappe auch Tickets ohne Frist als überfällig
	overdue = {
		**OPEN,
		"sla_resolution_by": [["is", "set"], ["<", str(now)]],
		"agreement_status": ["!=", "Paused"],
	}
	return {
		"cards": [
			card("Offen", OPEN),
			card("Ohne Verantwortlichen", {**OPEN, "sd_responsible": ["is", "not set"]}),
			card("Meine", {**OPEN, "sd_responsible": frappe.session.user}),
			card("Überfällig", overdue),
			card("Warten auf Kunde", {"sd_status": WAITING}),
			card("Freigabe ausstehend", {**OPEN, "sd_approval": "Ausstehend"}),
		],
		"clocks": get_clocks(),
		"weeks": get_weeks(today),
		"customers": get_customers(today),
		"contracts": get_contracts(today),
		"appointments": frappe.get_list(
			"Servicedesk Appointment",
			{"status": "Bestätigt", "ends_on": [">=", now]},
			["name", "issue", "customer", "subject", "starts_on", "technician"],
			order_by="starts_on asc",
			limit_page_length=8,
		),
		"expiries": frappe.get_list(
			"Servicedesk Expiry",
			[["active", "=", 1], ["expires_on", "is", "set"], ["expires_on", "<=", add_days(today, 60)]],
			["name", "title", "kind", "customer", "expires_on"],
			order_by="expires_on asc",
			limit_page_length=8,
		),
	}


def card(label: str, filters: dict) -> dict:
	conditions = []
	for field, value in filters.items():
		if not isinstance(value, list):
			value = ["=", value]
		for operator, operand in value if isinstance(value[0], list) else [value]:
			conditions.append([field, operator, operand])
	count = len(frappe.get_list("Issue", conditions, limit_page_length=0))
	return {"label": label, "filters": filters, "count": count}


def get_clocks() -> list[dict]:
	rows = frappe.get_list(
		"Ticket Time Entry",
		{"to_time": ["is", "not set"]},
		["user", "issue", "subject", "from_time"],
		order_by="from_time asc",
	)
	for row in rows:
		row.user_name = frappe.utils.get_fullname(row.user)
	return rows


def get_weeks(today) -> list[dict]:
	monday = getdate(add_days(today, -today.weekday()))
	first = getdate(add_days(monday, -7 * (WEEKS - 1)))
	weeks = {
		getdate(add_days(first, 7 * i)): {"hours": 0.0, "billing": 0.0, "contract": 0.0} for i in range(WEEKS)
	}
	for row in frappe.get_list(
		"Ticket Time Entry",
		{"from_time": [">=", first], "to_time": ["is", "set"]},
		["from_time", "hours", "billing_hours", "contract_hours"],
		limit_page_length=0,
	):
		day = getdate(row.from_time)
		week = weeks.get(getdate(add_days(day, -day.weekday())))
		if week:
			week["hours"] += flt(row.hours)
			week["billing"] += flt(row.billing_hours)
			week["contract"] += flt(row.contract_hours)
	return [{"start": start, **{k: flt(v, 2) for k, v in values.items()}} for start, values in weeks.items()]


def get_customers(today) -> list[dict]:
	"""Kunden mit den meisten Störungen der letzten 90 Tage."""
	counts = {}
	for row in frappe.get_list(
		"Issue",
		{
			"creation": [">=", add_to_date(today, days=-90)],
			"customer": ["is", "set"],
			"issue_type": ["in", ["Incident", "Major Incident"]],
		},
		["customer", "customer_name"],
		limit_page_length=0,
	):
		entry = counts.setdefault(
			row.customer, {"customer": row.customer, "label": row.customer_name or row.customer, "count": 0}
		)
		entry["count"] += 1
	return sorted(counts.values(), key=lambda c: (-c["count"], c["label"]))[:8]


def get_contracts(today) -> list[dict]:
	rows = []
	for name in frappe.get_list(
		"Servicedesk Contract", {"active": 1, "start_date": ["<=", today]}, pluck="name", limit_page_length=0
	):
		contract = frappe.get_cached_doc("Servicedesk Contract", name)
		if contract.end_date and getdate(contract.end_date) < today:
			continue
		rows.append({**contracts.status(contract, today), "customer": contract.customer})
	return sorted(rows, key=lambda c: -c["percent"])[:8]
