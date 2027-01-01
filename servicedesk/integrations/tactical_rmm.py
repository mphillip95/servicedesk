"""Liest Agents aus Tactical RMM und pflegt daraus die Geräteliste. Aufträge ans RMM gibt nur updates.py."""

from datetime import datetime

import frappe
import requests
from frappe import _
from frappe.utils import cint, cstr, now_datetime
from frappe.utils.data import convert_utc_to_system_timezone

STATUS = {"online": "Online", "offline": "Offline", "overdue": "Überfällig"}
TIMEOUT = (10, 60)


class AgentUnreachable(frappe.ValidationError):
	pass


def fetch(
	path: str,
	method: str = "GET",
	body: dict | None = None,
	key_field: str = "rmm_api_key",
	raw: bool = False,
):
	conf = frappe.get_cached_doc("Servicedesk Settings")
	key = conf.get_password(key_field, raise_exception=False)
	if not (conf.rmm_api_url and key):
		frappe.throw(_("Bitte API-Adresse und API-Schlüssel hinterlegen."))
	response = requests.request(
		method,
		f"{conf.rmm_api_url}{path}",
		json=body,
		headers={"X-API-KEY": key, "Accept": "application/json"},
		timeout=TIMEOUT,
		# requests würde den X-API-KEY bei einer Weiterleitung an fremde Server mitschicken
		allow_redirects=False,
	)
	if response.status_code in (401, 403):
		frappe.throw(_("Tactical RMM lehnt den API-Schlüssel ab (HTTP {0}).").format(response.status_code))
	if response.status_code == 400 and "contact the agent" in response.text:
		raise AgentUnreachable(_("Das Gerät ist nicht erreichbar."))
	if response.status_code != 200:
		frappe.throw(
			_("Tactical RMM antwortet mit HTTP {0}. Stimmt die API-Adresse?").format(response.status_code)
		)
	try:
		data = response.json()
	except ValueError:
		data = None
	if not raw and not isinstance(data, list | dict):
		frappe.throw(
			_("Unerwartete Antwort. Bitte die API-Adresse eintragen (api.…), nicht die Weboberfläche.")
		)
	return data


def scheduled_sync():
	if not cint(frappe.db.get_single_value("Servicedesk Settings", "rmm_enabled")):
		return
	frappe.enqueue(
		"servicedesk.integrations.tactical_rmm.sync_in_background",
		queue="long",
		job_id="servicedesk_rmm_sync",
		deduplicate=True,
	)


def sync_in_background():
	try:
		sync()
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title="Servicedesk: RMM-Abgleich fehlgeschlagen")
		set_result(f"Fehler: {frappe.utils.strip_html(str(e))[:300]}")
		frappe.db.commit()  # nosemgrep: Hintergrundjob, der Fehler soll sichtbar bleiben


def set_result(text: str):
	frappe.db.set_single_value("Servicedesk Settings", {"rmm_last_result": text}, update_modified=False)


def sync() -> str:
	agents = fetch("/agents/")
	if not isinstance(agents, list):
		frappe.throw(_("Tactical RMM hat keine Geräteliste geliefert."))
	customers = map_clients({cstr(a.get("client_name")) for a in agents if a.get("client_name")})
	seen, created, failed = set(), 0, 0
	for agent in agents:
		if not agent.get("agent_id"):
			continue
		seen.add(agent["agent_id"])
		frappe.db.savepoint("sd_agent")
		try:
			created += save_agent(agent, customers)
		except Exception:
			frappe.db.rollback(save_point="sd_agent")
			frappe.log_error(title=f"Servicedesk: Gerät {agent.get('hostname')} nicht übernommen")
			failed += 1

	removed = deactivate_missing(seen)
	text = f"{len(seen)} Clients gelesen, {created} neu, {removed} nicht mehr im RMM"
	if failed:
		text += f", {failed} fehlerhaft (siehe Error Log)"
	unmapped = sum(1 for c in customers.values() if not c)
	if unmapped:
		text += f", {unmapped} RMM-Kunden noch nicht zugeordnet"
	set_result(text)
	frappe.db.set_single_value(
		"Servicedesk Settings", {"rmm_last_sync": now_datetime()}, update_modified=False
	)
	return text


def map_clients(names: set) -> dict:
	"""Ergänzt unbekannte RMM-Kunden in den Einstellungen und liefert RMM-Name -> ERPNext-Kunde."""
	conf = frappe.get_doc("Servicedesk Settings")
	known = {row.rmm_client: row.customer for row in conf.rmm_clients}
	new = sorted(names - set(known))
	for name in new:
		matches = frappe.get_all("Customer", {"customer_name": name, "disabled": 0}, pluck="name", limit=2)
		known[name] = matches[0] if len(matches) == 1 else None
		conf.append("rmm_clients", {"rmm_client": name, "customer": known[name]})
	if new:
		conf.flags.ignore_permissions = True
		conf.save()
	return known


def save_agent(agent: dict, customers: dict) -> int:
	name = frappe.db.get_value("Servicedesk Device", {"agent_id": agent["agent_id"]})
	doc = frappe.get_doc("Servicedesk Device", name) if name else frappe.new_doc("Servicedesk Device")
	customer = customers.get(cstr(agent.get("client_name")))
	checks = agent.get("checks") or {}
	doc.update(
		{
			"agent_id": agent["agent_id"],
			"hostname": agent.get("hostname") or agent["agent_id"],
			"device_type": "Server" if agent.get("monitoring_type") == "server" else "Arbeitsplatz",
			"description": short(agent.get("description")),
			"status": STATUS.get(agent.get("status"), ""),
			"active": 1,
			"last_seen": parse_time(agent.get("last_seen")),
			"logged_in_user": short(agent.get("logged_username")).strip("-"),
			"operating_system": short(agent.get("operating_system")),
			"make_model": short(agent.get("make_model")),
			"serial_number": short(agent.get("serial_number")),
			"cpu": join(agent.get("cpu_model")),
			"disks": join(agent.get("physical_disks")),
			"local_ips": join(agent.get("local_ips")),
			"public_ip": short(agent.get("public_ip")),
			"needs_reboot": cint(agent.get("needs_reboot")),
			"patches_pending": cint(agent.get("has_patches_pending")),
			"maintenance_mode": cint(agent.get("maintenance_mode")),
			"checks_failing": cint(checks.get("failing")),
			"agent_version": short(agent.get("version")),
			"rmm_client": short(agent.get("client_name")),
			"rmm_site": short(agent.get("site_name")),
			"last_sync": now_datetime(),
		}
	)
	# Ohne Zuordnung bleibt ein von Hand gesetzter Kunde bestehen
	if customer:
		doc.customer = customer
	doc.flags.ignore_permissions = True
	doc.save()
	return 0 if name else 1


def deactivate_missing(seen: set) -> int:
	# Eine leere Liste heißt eher "keine Rechte" als "alle Geräte gelöscht"
	if not seen:
		return 0
	gone = [
		d.name
		for d in frappe.get_all(
			"Servicedesk Device", {"agent_id": ["is", "set"], "active": 1}, ["name", "agent_id"]
		)
		if d.agent_id not in seen
	]
	for name in gone:
		frappe.db.set_value("Servicedesk Device", name, {"active": 0, "status": ""})
	return len(gone)


def short(value) -> str:
	return cstr(value)[:140]


def join(value) -> str:
	if isinstance(value, list | tuple):
		return "\n".join(cstr(v) for v in value)
	return cstr(value)


def parse_time(value):
	if not value:
		return None
	try:
		moment = datetime.fromisoformat(cstr(value).replace("Z", "+00:00"))
	except ValueError:
		return None
	return convert_utc_to_system_timezone(moment).replace(tzinfo=None, microsecond=0)


@frappe.whitelist()
def get_links(device: str) -> dict | None:
	doc = frappe.get_doc("Servicedesk Device", device)
	doc.check_permission("read")
	base = frappe.db.get_single_value("Servicedesk Settings", "rmm_web_url")
	if not (base and doc.agent_id):
		return None
	agent = frappe.utils.quoted(doc.agent_id)
	return {"agent": f"{base}/agents/{agent}", "control": f"{base}/takecontrol/{agent}"}
