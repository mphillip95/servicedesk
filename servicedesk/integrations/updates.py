"""Verteilt Updates über Tactical RMM. Nur dieses Modul löst auf Kundengeräten etwas aus.

Installiert werden ausschließlich Chocolatey-Pakete, die am Programm hinterlegt sind. Freie Befehle gibt es nicht.
"""

import re
from collections import Counter

import frappe
import requests
from frappe import _
from frappe.utils import add_to_date, cint, cstr, escape_html, get_datetime, now_datetime

from servicedesk.events.issue import CLOSED
from servicedesk.integrations import vulnerabilities as vuln
from servicedesk.integrations.tactical_rmm import AgentUnreachable, fetch
from servicedesk.merge import target_of

DOCTYPE = "Servicedesk Update"
ROLE = "Servicedesk Updates"
WAITING, RUNNING, CANCELLED = "Wartet", "Läuft", "Abgebrochen"
DONE, UNCHANGED, FAILED, UNKNOWN = "Aktualisiert", "Nicht aktualisiert", "Fehlgeschlagen", "Unklar"
OPEN = (WAITING, RUNNING)
MAX_PER_START = 50
# Der Agent bricht Chocolatey nach 20 Minuten selbst ab
GIVE_UP_MINUTES = 60
WAIT_DAYS = 7

# Bewusst ohne Paket: TeamViewer, AnyDesk, OpenVPN und FortiClient (eigene Konfiguration oder Lizenz),
# WinRAR (Kauflizenz je Version) und Node.js (Versionssprung bricht Anwendungen)
PACKAGES = {
	"7-Zip": "7zip",
	"Adobe Acrobat / Reader": "adobereader",
	"FileZilla": "filezilla",
	"Foxit PDF Reader": "foxitreader",
	"GIMP": "gimp",
	"Git": "git",
	"Google Chrome": "googlechrome",
	"Greenshot": "greenshot",
	"KeePass": "keepass",
	"KeePassXC": "keepassxc",
	"LibreOffice": "libreoffice-fresh",
	"Microsoft Edge": "microsoft-edge",
	"Mozilla Firefox": "firefox",
	"Mozilla Thunderbird": "thunderbird",
	"Notepad++": "notepadplusplus",
	"PuTTY": "putty",
	"VLC media player": "vlc",
	"WinSCP": "winscp",
	"Wireshark": "wireshark",
	"Zoom": "zoom",
}


def fill_packages():
	"""Patch: trägt die Pakete einmalig nach. Später von Hand geleerte Felder bleiben leer."""
	for product, package in PACKAGES.items():
		if frappe.db.exists("Servicedesk Software Product", {"name": product, "choco": ["is", "not set"]}):
			frappe.db.set_value("Servicedesk Software Product", product, "choco", package)


def is_package(name: str | None) -> bool:
	return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name or ""))


def call(path: str, method: str = "GET", body: dict | None = None):
	return fetch(path, method, body, key_field="patch_api_key", raw=method != "GET")


def enabled() -> bool:
	conf = frappe.get_cached_doc("Servicedesk Settings")
	return bool(conf.rmm_enabled and conf.patch_enabled)


def check_access():
	if ROLE not in frappe.get_roles():
		frappe.throw(
			_("Updates verteilen darf nur, wer die Rolle {0} hat.").format(ROLE), frappe.PermissionError
		)
	if not enabled():
		frappe.throw(_("Das Verteilen von Updates ist in den Servicedesk-Einstellungen nicht eingeschaltet."))


# --- Auswahl und Start ---


@frappe.whitelist(methods=["GET"])
def get_candidates(version: str | None = None, issue: str | None = None) -> list[dict]:
	check_access()
	if issue:
		ticket = frappe.get_doc("Issue", issue)
		ticket.check_permission("read")
		found = vuln.get_findings().get(ticket.customer or "", [])
		wanted = [(i.device, i.product, i.version, i.fixed_in) for i in found]
	else:
		doc = frappe.get_doc("Servicedesk Software Version", version)
		devices = frappe.get_all(
			"Servicedesk Device Software", {"software_version": doc.name}, pluck="device", limit_page_length=0
		)
		wanted = [(device, doc.product, doc.version, doc.fixed_in) for device in devices]

	visible = {
		d.name: d
		for d in frappe.get_list(
			"Servicedesk Device",
			{"name": ["in", [w[0] for w in wanted] or [""]], "active": 1, "agent_id": ["is", "set"]},
			["name", "hostname", "customer", "device_type", "status", "logged_in_user"],
			limit_page_length=0,
		)
	}
	packages = get_packages()
	running = {
		(u.device, u.product)
		for u in frappe.get_all(DOCTYPE, {"status": ["in", OPEN]}, ["device", "product"], limit_page_length=0)
	}
	rows = []
	for device, product, installed, fixed_in in wanted:
		if device not in visible:
			continue
		rows.append(
			{
				**visible[device],
				"device": device,
				"customer_name": frappe.db.get_value("Customer", visible[device].customer, "customer_name")
				if visible[device].customer
				else None,
				"product": product,
				"version": installed,
				"fixed_in": fixed_in,
				"package": packages.get(product),
				"running": (device, product) in running,
			}
		)
	return sorted(rows, key=lambda r: (r["product"], r["customer_name"] or "", r["hostname"]))


def get_packages() -> dict:
	rows = frappe.get_all(
		"Servicedesk Software Product", {"active": 1, "choco": ["is", "set"]}, ["name", "choco"]
	)
	return {r.name: r.choco for r in rows if is_package(r.choco)}


@frappe.whitelist(methods=["POST"])
def start(items: list | str, start_after: str | None = None, issue: str | None = None) -> int:
	check_access()
	items = frappe.parse_json(items)
	pairs = {(cstr(i.get("device")), cstr(i.get("product"))) for i in items}
	if not pairs:
		frappe.throw(_("Bitte mindestens ein Gerät auswählen."))
	if len(pairs) > MAX_PER_START:
		frappe.throw(_("Höchstens {0} Updates auf einmal.").format(MAX_PER_START))
	after = get_datetime(start_after) if start_after else None
	if after and after > add_to_date(now_datetime(), days=30):
		frappe.throw(_("Der Start darf höchstens 30 Tage in der Zukunft liegen."))
	if issue:
		frappe.get_doc("Issue", issue).check_permission("read")

	# Zwei gleichzeitige Starts sollen nicht dasselbe Update doppelt anlegen
	frappe.db.get_value("Role", ROLE, "name", for_update=True)
	packages, created = get_packages(), {}
	for device_name, product in sorted(pairs):
		device = frappe.get_doc("Servicedesk Device", device_name)
		device.check_permission("read")
		if not (device.active and device.agent_id):
			frappe.throw(_("{0} ist nicht mit Tactical RMM verbunden.").format(device.hostname))
		if product not in packages:
			frappe.throw(_("Für {0} ist kein Chocolatey-Paket hinterlegt.").format(product))
		versions = installed_versions(device_name, product)
		if not versions:
			frappe.throw(_("{0} ist auf {1} nicht installiert.").format(product, device.hostname))
		if frappe.db.exists(DOCTYPE, {"device": device_name, "product": product, "status": ["in", OPEN]}):
			continue
		doc = frappe.new_doc(DOCTYPE)
		doc.update(
			{
				"device": device_name,
				"hostname": device.hostname,
				"customer": device.customer,
				"issue": find_ticket(device.customer, issue),
				"product": product,
				"package": packages[product],
				"from_version": ", ".join(versions),
				"status": WAITING,
				"start_after": after,
				"started_by": frappe.session.user,
			}
		)
		doc.insert(ignore_permissions=True)
		created.setdefault(doc.issue, []).append(doc)
	for ticket, docs in created.items():
		when = f" ab {frappe.utils.format_datetime(after, 'dd.MM.yyyy HH:mm')}" if after else ""
		comment(ticket, f"Updates beauftragt{when}", [f"{d.product} auf {d.hostname}" for d in docs])
	enqueue()
	return sum(len(docs) for docs in created.values())


def find_ticket(customer: str | None, issue: str | None) -> str | None:
	if issue and (frappe.db.get_value("Issue", issue, "customer") or None) == (customer or None):
		return issue
	return frappe.db.get_value(
		"Issue",
		{"sd_source": vuln.SOURCE, "customer": customer or ["is", "not set"], "sd_status": ["!=", CLOSED]},
	)


@frappe.whitelist(methods=["POST"])
def cancel(update: str) -> None:
	check_access()
	status = frappe.db.get_value(DOCTYPE, update, "status", for_update=True)
	if status != WAITING:
		frappe.throw(_("Abbrechen geht nur, solange das Update noch wartet."))
	frappe.db.set_value(DOCTYPE, update, {"status": CANCELLED, "finished_on": now_datetime()})


def comment(issue: str | None, title: str, lines: list[str]):
	issue = issue and target_of(issue)
	if not issue or not frappe.db.exists("Issue", issue):
		return
	rows = "".join(f"<li>{escape_html(line)}</li>" for line in lines)
	frappe.get_doc("Issue", issue).add_comment("Info", f"{escape_html(title)}:<ul>{rows}</ul>")


# --- Abarbeitung im Hintergrund ---


def enqueue():
	frappe.enqueue(
		"servicedesk.integrations.updates.process",
		queue="default",
		timeout=1500,
		job_id="servicedesk_updates",
		deduplicate=True,
		enqueue_after_commit=True,
	)


def scheduled():
	if frappe.db.exists(DOCTYPE, {"status": ["in", OPEN]}):
		enqueue()


def process():
	finished = []
	for name in frappe.get_all(DOCTYPE, {"status": RUNNING}, pluck="name", order_by="creation asc"):
		guarded(name, poll, finished)
	if enabled():
		# Zwei Installationen gleichzeitig blockieren sich auf einem Windows-Gerät gegenseitig
		busy = set(frappe.get_all(DOCTYPE, {"status": RUNNING}, pluck="device"))
		for row in frappe.get_all(
			DOCTYPE, {"status": WAITING}, ["name", "device", "start_after"], order_by="creation asc"
		):
			if row.device in busy or (row.start_after and row.start_after > now_datetime()):
				continue
			guarded(row.name, begin, finished)
			if frappe.db.get_value(DOCTYPE, row.name, "status") == RUNNING:
				busy.add(row.device)
	report(finished)
	vuln.commit()


def guarded(name: str, action, finished: list):
	try:
		doc = frappe.get_doc(DOCTYPE, name)
		action(doc)
		if doc.status not in OPEN:
			finished.append(doc)
	except Exception:
		if not frappe.flags.in_test:
			frappe.db.rollback()
		frappe.clear_messages()
		frappe.log_error(title=f"Servicedesk: Update {name}")
	vuln.commit()


def save(doc, **values):
	if values.get("status") not in (None, *OPEN):
		values["finished_on"] = now_datetime()
	doc.db_set(values)


def get_actions(agent: str, package: str) -> list[dict]:
	return [
		a
		for a in call(f"/agents/{agent}/pendingactions/")
		if a.get("action_type") == "chocoinstall" and (a.get("details") or {}).get("name") == package
	]


def begin(doc):
	# Zwischen Auswahl und Start kann jemand abgebrochen haben
	if frappe.db.get_value(DOCTYPE, doc.name, "status", for_update=True) != WAITING:
		return
	if get_datetime(doc.start_after or doc.creation) < add_to_date(now_datetime(), days=-WAIT_DAYS):
		save(doc, status=FAILED, result=f"Das Gerät war {WAIT_DAYS} Tage nicht erreichbar.")
		return
	agent = frappe.db.get_value("Servicedesk Device", {"name": doc.device, "active": 1}, "agent_id")
	if not agent:
		save(doc, status=FAILED, result="Das Gerät ist nicht mehr in Tactical RMM.")
		return
	try:
		last = max((cint(a["id"]) for a in get_actions(agent, doc.package)), default=0)
	except requests.RequestException:
		return
	except frappe.ValidationError as e:
		save(doc, status=FAILED, result=str(e))
		return
	# Vor dem Auftrag festhalten: Lieber ein Update mit unklarem Ausgang als eines, das doppelt läuft
	save(doc, status=RUNNING, started_on=now_datetime(), last_action=last, result=None)
	vuln.commit()
	try:
		call(f"/software/{agent}/", "POST", {"name": doc.package})
	except AgentUnreachable:
		save(
			doc, status=WAITING, started_on=None, result="Gerät nicht erreichbar, der nächste Versuch folgt."
		)
	except requests.RequestException:
		# Der Auftrag kann trotzdem angekommen sein. Das klärt poll
		save(doc, result="Keine Antwort auf den Auftrag, das Ergebnis wird geprüft.")
	except frappe.ValidationError as e:
		save(doc, status=FAILED, result=str(e))


def poll(doc):
	agent = frappe.db.get_value("Servicedesk Device", doc.device, "agent_id")
	action = next(
		(
			a
			for a in sorted(get_actions(agent, doc.package), key=lambda a: cint(a["id"]))
			if cint(a["id"]) > cint(doc.last_action)
		),
		None,
	)
	if not action or action.get("status") != "completed":
		if get_datetime(doc.started_on) < add_to_date(now_datetime(), minutes=-GIVE_UP_MINUTES):
			save(
				doc, status=UNKNOWN, result="Tactical RMM hat kein Ergebnis gemeldet. Bitte am Gerät prüfen."
			)
		return
	details = action.get("details") or {}
	output = cstr(details.get("output"))[-5000:]
	versions = refresh(doc, agent)
	after = ", ".join(versions or [])
	if not details.get("installed"):
		save(doc, status=FAILED, output=output, to_version=after, result="Chocolatey meldet einen Fehler.")
	elif versions is None:
		save(
			doc,
			status=UNKNOWN,
			output=output,
			result="Chocolatey meldet Erfolg, die installierte Version ließ sich aber nicht lesen.",
		)
	elif set(versions) & set(doc.from_version.split(", ")):
		save(
			doc,
			status=UNCHANGED,
			output=output,
			to_version=after,
			result="Die alte Version ist noch installiert. Vielleicht gibt es keine neuere, oder sie steht daneben.",
		)
	else:
		save(doc, status=DONE, output=output, to_version=after, result=None)


def refresh(doc, agent: str) -> list[str] | None:
	"""Liest die Softwareliste frisch vom Gerät. None heißt: nicht überprüfbar."""
	try:
		call(f"/software/{agent}/", "PUT")
		data = call(f"/software/{agent}/")
	except (requests.RequestException, frappe.ValidationError):
		frappe.clear_messages()
		return None
	software = data.get("software") if isinstance(data, dict) else None
	if not isinstance(software, list):
		return None
	device = frappe.db.get_value("Servicedesk Device", doc.device, ["name", "customer"], as_dict=True)
	vuln.save_software(device, software, vuln.load_products(), Counter())
	vuln.update_device_names()
	return installed_versions(doc.device, doc.product)


def installed_versions(device: str, product: str) -> list[str]:
	return sorted(
		frappe.get_all("Servicedesk Device Software", {"device": device, "product": product}, pluck="version")
	)


def report(finished: list):
	"""Eine Notiz je Ticket statt einer je Gerät."""
	groups = {}
	for doc in finished:
		line = f"{doc.product} auf {doc.hostname}: {doc.status}"
		if doc.status == DONE:
			line += f", {doc.from_version} → {doc.to_version or 'entfernt'}"
		elif doc.result:
			line += f". {doc.result}"
		groups.setdefault(doc.issue, []).append(line)
	for issue, lines in groups.items():
		comment(issue, "Ergebnis der Updates", lines)
