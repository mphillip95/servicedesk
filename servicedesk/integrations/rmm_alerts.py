"""Macht aus Alarmen in Tactical RMM Tickets. Liest nur, im RMM wird nichts verändert."""

import frappe
from frappe.utils import add_to_date, cint, cstr, escape_html, get_datetime, now_datetime

from servicedesk.events.issue import CLOSED, NEW
from servicedesk.integrations.tactical_rmm import fetch, parse_time
from servicedesk.utils import notify

DAYS = 30


def scheduled():
	conf = frappe.get_cached_doc("Servicedesk Settings")
	if conf.rmm_enabled and conf.rmm_alerts:
		frappe.enqueue(
			"servicedesk.integrations.rmm_alerts.sync_in_background",
			queue="long",
			job_id="servicedesk_rmm_alerts",
			deduplicate=True,
		)


def sync_in_background():
	try:
		sync()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Servicedesk: RMM-Alarme nicht gelesen")
		frappe.db.commit()  # nosemgrep: Hintergrundjob, der Fehler soll sichtbar bleiben


def sync() -> int:
	conf = frappe.get_cached_doc("Servicedesk Settings")
	levels = ["error"] if conf.rmm_alert_level == "Error" else ["error", "warning"]
	# Tactical RMM verwendet für die gefilterte Liste PATCH, geändert wird dabei nichts
	rows = fetch("/alerts/", "PATCH", {"timeFilter": DAYS, "severityFilter": levels, "snoozedFilter": False})
	newest = add_to_date(now_datetime(), minutes=-cint(conf.rmm_alert_delay))
	since = get_datetime(conf.rmm_alerts_since or now_datetime())
	created = 0
	for row in sorted(rows, key=lambda r: cstr(r.get("alert_time"))):
		alert_id = cstr(row.get("id"))
		known = frappe.db.get_value("Servicedesk RMM Alert", alert_id, ["name", "resolved"], as_dict=True)
		if known:
			if row.get("resolved") and not known.resolved:
				resolve(alert_id, conf)
			continue
		moment = parse_time(row.get("alert_time"))
		if row.get("resolved") or not moment or moment < since or moment > newest:
			continue
		device = frappe.db.get_value(
			"Servicedesk Device",
			{"agent_id": row.get("agent_id") or "-"},
			["name", "hostname", "customer", "maintenance_mode"],
			as_dict=True,
		)
		if device and device.maintenance_mode:
			continue
		created += open_ticket(alert_id, row, moment, device, conf)
	return created


def open_ticket(alert_id: str, row: dict, moment, device, conf) -> int:
	message = cstr(row.get("message")).strip() or "Alarm ohne Text"
	hostname = device.hostname if device else cstr(row.get("hostname"))
	alert = frappe.new_doc("Servicedesk RMM Alert")
	alert.update(
		{
			"alert_id": alert_id,
			"message": message,
			"severity": cstr(row.get("severity")).capitalize(),
			"device": device and device.name,
			"alert_time": moment,
		}
	)
	issue = find_open(device and device.name, message)
	if issue:
		frappe.get_doc("Issue", issue).add_comment("Info", escape_html(f"Alarm erneut ausgelöst: {message}"))
	else:
		doc = frappe.new_doc("Issue")
		doc.update(
			{
				"subject": (message if hostname and hostname in message else f"{hostname}: {message}")[:140],
				"description": f"<p>{escape_html(message)}</p><p>Gerät: {escape_html(hostname)}, "
				f"Schweregrad: {alert.severity}, ausgelöst: {frappe.utils.format_datetime(moment, 'dd.MM.yyyy HH:mm')}</p>",
				"issue_type": "Incident" if frappe.db.exists("Issue Type", "Incident") else None,
				"priority": conf.rmm_alert_priority,
				"customer": device and device.customer,
				"sd_device": device and device.name,
				"sd_internal": conf.rmm_alert_internal,
				"sd_source": "RMM-Alarm",
			}
		)
		doc.insert(ignore_permissions=True)
		issue = doc.name
	created = not frappe.db.exists("Servicedesk RMM Alert", {"issue": issue})
	alert.issue = issue
	alert.insert(ignore_permissions=True)
	return cint(created)


def find_open(device: str | None, message: str) -> str | None:
	"""Derselbe Alarm am selben Gerät gehört in das noch offene Ticket."""
	if not device:
		return None
	for name in frappe.get_all(
		"Servicedesk RMM Alert",
		{"device": device, "message": message, "issue": ["is", "set"]},
		pluck="issue",
		order_by="creation desc",
		limit=5,
	):
		if frappe.db.get_value("Issue", name, "sd_status") not in (None, CLOSED):
			return name
	return None


def resolve(alert_id: str, conf):
	alert = frappe.get_doc("Servicedesk RMM Alert", alert_id)
	alert.db_set({"resolved": 1, "resolved_on": now_datetime()})
	if not alert.issue or frappe.db.exists("Servicedesk RMM Alert", {"issue": alert.issue, "resolved": 0}):
		return
	close_if_untouched(alert.issue, "Der Alarm ist im RMM behoben.", close=conf.rmm_alert_close)


def close_if_untouched(name: str, text: str, close=True):
	"""Schließt nur Tickets, die noch niemand übernommen oder bearbeitet hat."""
	issue = frappe.get_doc("Issue", name)
	if issue.sd_status == CLOSED:
		return
	issue.add_comment("Info", text)
	worked = frappe.db.exists("Ticket Time Entry", {"issue": name})
	if close and issue.sd_status == NEW and not worked:
		issue.sd_status = CLOSED
		issue.flags.sd_no_mail = True
		issue.save(ignore_permissions=True)
	elif issue.sd_responsible:
		notify([issue.sd_responsible], f"{name}: {text}", name)
