"""Gleicht die Softwarelisten aus Tactical RMM mit bekannten Schwachstellen ab und legt Update-Tickets an.

Quellen: NVD (alle Schwachstellen) und der KEV-Katalog der CISA (aktiv ausgenutzte). An die NVD gehen nur
Programmkennung und Version. Geprüft wird, was unter "Servicedesk Software Product" eingetragen ist.
"""

import json
import re
import time
from collections import Counter
from fnmatch import fnmatchcase

import frappe
import requests
from frappe.utils import add_to_date, cint, cstr, escape_html, flt, now_datetime

from servicedesk.events.issue import CLOSED
from servicedesk.integrations.rmm_alerts import close_if_untouched
from servicedesk.integrations.tactical_rmm import fetch, short

NVD = "https://services.nvd.nist.gov/rest/json/cves/2.0"
KEV = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
SOURCE = "Schwachstellen"
PAGE = 2000
MAX_CHECKS = 400
RECHECK_HOURS = 20

# Programm: (NVD-Kennung, Namen in der Softwareliste). Alle Kennungen sind gegen die NVD geprüft.
PRODUCTS = {
	"7-Zip": ("7-zip:7-zip", "7-Zip *"),
	"Adobe Acrobat / Reader": (
		"adobe:acrobat_reader_dc",
		"Adobe Acrobat Reader*\nAdobe Acrobat (64-bit)\nAdobe Acrobat DC*",
	),
	"AnyDesk": ("anydesk:anydesk", "AnyDesk*"),
	"FileZilla": ("filezilla-project:filezilla_client", "FileZilla *"),
	"FortiClient": ("fortinet:forticlient", "FortiClient*"),
	"Foxit PDF Reader": ("foxit:pdf_reader", "Foxit PDF Reader*"),
	"GIMP": ("gimp:gimp", "GIMP *"),
	"Git": ("git-scm:git", "Git\nGit version *"),
	"Google Chrome": ("google:chrome", "Google Chrome"),
	"Greenshot": ("getgreenshot:greenshot", "Greenshot *"),
	"KeePass": ("keepass:keepass", "KeePass Password Safe 2*"),
	"KeePassXC": ("keepassxc:keepassxc", "KeePassXC*"),
	"LibreOffice": ("libreoffice:libreoffice", "LibreOffice *"),
	"Microsoft Edge": ("microsoft:edge_chromium", "Microsoft Edge"),
	# Firefox und Thunderbird ESR haben eigene Fehlerbehebungen, die NVD trennt das nicht sauber
	"Mozilla Firefox": ("mozilla:firefox", "Mozilla Firefox (*"),
	"Mozilla Thunderbird": ("mozilla:thunderbird", "Mozilla Thunderbird (*"),
	"Node.js": ("nodejs:node.js", "Node.js"),
	"Notepad++": ("notepad-plus-plus:notepad\\+\\+", "Notepad++*"),
	"OpenVPN": ("openvpn:openvpn", "OpenVPN 2*"),
	"PuTTY": ("putty:putty", "PuTTY release *"),
	"TeamViewer": ("teamviewer:teamviewer", "TeamViewer*"),
	"VLC media player": ("videolan:vlc_media_player", "VLC media player*"),
	"WinRAR": ("rarlab:winrar", "WinRAR *"),
	"WinSCP": ("winscp:winscp", "WinSCP *"),
	"Wireshark": ("wireshark:wireshark", "Wireshark *"),
	"Zoom": ("zoom:workplace_desktop", "Zoom Workplace*"),
}


def add_products():
	from servicedesk.integrations.updates import PACKAGES

	for product, (cpe, patterns) in PRODUCTS.items():
		if not frappe.db.exists("Servicedesk Software Product", product):
			doc = frappe.new_doc("Servicedesk Software Product")
			doc.update(
				{
					"product": product,
					"cpe": cpe,
					"patterns": patterns,
					"active": 1,
					"choco": PACKAGES.get(product),
				}
			)
			doc.insert(ignore_permissions=True)


def scheduled():
	conf = frappe.get_cached_doc("Servicedesk Settings")
	if conf.vuln_enabled and conf.rmm_enabled:
		enqueue()


def enqueue():
	frappe.enqueue(
		"servicedesk.integrations.vulnerabilities.run_in_background",
		queue="long",
		timeout=2 * 3600,
		job_id="servicedesk_vulnerabilities",
		deduplicate=True,
	)


def run_in_background():
	try:
		run()
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title="Servicedesk: Schwachstellenprüfung fehlgeschlagen")
		save_result(vuln_last_result=f"Fehler: {frappe.utils.strip_html(str(e))[:300]}")
		commit()


def commit():
	# Zwischenstand sichern, der Abgleich läuft bei vielen Programmen über eine Stunde
	if not frappe.flags.in_test:
		frappe.db.commit()  # nosemgrep: Hintergrundjob mit vielen langsamen Abfragen


def save_result(**values):
	frappe.db.set_single_value("Servicedesk Settings", values, update_modified=False)


def run() -> str:
	devices, unknown = read_software()
	update_device_names()
	commit()
	checked, failed = check_versions()
	tickets = update_tickets() if frappe.db.get_single_value("Servicedesk Settings", "vuln_tickets") else 0
	total = frappe.db.count("Servicedesk Software Version")
	vulnerable = frappe.db.count("Servicedesk Software Version", {"cve_count": [">", 0]})
	text = (
		f"{devices} Geräte gelesen, {vulnerable} von {total} Programmversionen mit bekannten Schwachstellen, "
		f"{tickets} neue Tickets. {len(unknown)} Programme ohne Zuordnung wurden nicht geprüft."
	)
	if failed:
		text += f" {failed} Abfragen sind fehlgeschlagen und werden nächste Nacht wiederholt."
	save_result(
		vuln_last_run=now_datetime(),
		vuln_last_result=text,
		vuln_unknown=json.dumps(unknown.most_common(500), ensure_ascii=False),
	)
	return text


# --- Softwarelisten ---


def load_products() -> list[tuple]:
	return [
		(p.name, [line.strip().lower() for line in (p.patterns or "").splitlines() if line.strip()])
		for p in frappe.get_all("Servicedesk Software Product", {"active": 1}, ["name", "patterns"])
	]


def match(name: str, products: list[tuple]) -> str | None:
	# Eckige Klammern haben in fnmatch eine Sonderbedeutung, in Programmnamen sind es normale Zeichen
	lowered = name.lower()
	for product, patterns in products:
		if any(fnmatchcase(lowered, p.replace("[", "[[]")) for p in patterns):
			return product
	return None


def read_software() -> tuple[int, Counter]:
	products, unknown, count, failed = load_products(), Counter(), 0, 0
	for device in frappe.get_all(
		"Servicedesk Device",
		{"active": 1, "agent_id": ["is", "set"]},
		["name", "agent_id", "customer"],
		limit_page_length=0,
	):
		try:
			data = fetch(f"/software/{device.agent_id}/")
		except Exception:
			failed += 1
			if failed >= 3 and not count:
				# Kein einzelnes Gerät, sondern Schlüssel, Rechte oder Verbindung
				raise
			frappe.clear_messages()
			frappe.log_error(title=f"Servicedesk: Softwareliste von {device.name} nicht gelesen")
			continue
		# Ohne Liste (Linux, Mac, neuer Client) liefert das RMM []
		software = data.get("software") if isinstance(data, dict) else None
		if not isinstance(software, list):
			continue
		count += 1
		save_software(device, software, products, unknown)
	remove_inactive()
	return count, unknown


def save_software(device, software: list, products: list, unknown: Counter):
	found = {}
	for item in software:
		name, version = cstr(item.get("name")).strip(), cstr(item.get("version")).strip()
		if not name:
			continue
		product = match(name, products)
		if not product:
			unknown[name[:140]] += 1
		elif re.fullmatch(r"\d+(\.\d+){0,5}", version):
			found[(product, version)] = name

	for row in frappe.get_all(
		"Servicedesk Device Software", {"device": device.name}, ["name", "product", "version", "customer"]
	):
		if (row.product, row.version) in found and row.customer == device.customer:
			found.pop((row.product, row.version))
		else:
			frappe.db.delete("Servicedesk Device Software", {"name": row.name})
	for (product, version), name in found.items():
		doc = frappe.new_doc("Servicedesk Device Software")
		doc.update(
			{
				"device": device.name,
				"customer": device.customer,
				"product": product,
				"software_name": short(name),
				"version": version,
				"software_version": get_version(product, version),
			}
		)
		doc.insert(ignore_permissions=True)


def get_version(product: str, version: str) -> str:
	name = frappe.db.get_value("Servicedesk Software Version", {"product": product, "version": version})
	if name:
		return name
	doc = frappe.new_doc("Servicedesk Software Version")
	doc.update({"product": product, "version": version})
	doc.insert(ignore_permissions=True)
	return doc.name


def remove_inactive():
	"""Software entfernter Geräte und Versionen, die nirgends mehr installiert sind."""
	active = set(frappe.get_all("Servicedesk Device", {"active": 1}, pluck="name", limit_page_length=0))
	installed = set()
	for row in frappe.get_all(
		"Servicedesk Device Software", fields=["name", "device", "software_version"], limit_page_length=0
	):
		if row.device in active:
			installed.add(row.software_version)
		else:
			frappe.db.delete("Servicedesk Device Software", {"name": row.name})
	for name in frappe.get_all("Servicedesk Software Version", pluck="name", limit_page_length=0):
		if name not in installed:
			frappe.db.delete("Servicedesk Software Version", {"name": name})


def update_device_names():
	"""Gerätenamen an der Programmversion, damit schon die Liste zeigt, wo sie installiert ist."""
	hosts = dict(
		frappe.get_all("Servicedesk Device", fields=["name", "hostname"], as_list=True, limit_page_length=0)
	)
	installed = {}
	for row in frappe.get_all(
		"Servicedesk Device Software", fields=["device", "software_version"], limit_page_length=0
	):
		installed.setdefault(row.software_version, set()).add(hosts.get(row.device) or row.device)
	for name in frappe.get_all("Servicedesk Software Version", pluck="name", limit_page_length=0):
		names = ", ".join(sorted(installed.get(name, ())))
		frappe.db.set_value(
			"Servicedesk Software Version", name, "device_names", names, update_modified=False
		)


@frappe.whitelist(methods=["GET"])
def get_devices(version: str) -> list[dict]:
	frappe.has_permission("Servicedesk Software Version", "read", throw=True)
	names = frappe.get_all(
		"Servicedesk Device Software", {"software_version": version}, pluck="device", limit_page_length=0
	)
	rows = frappe.get_list(
		"Servicedesk Device",
		{"name": ["in", names or [""]], "active": 1},
		["name", "hostname", "customer", "rmm_client", "logged_in_user", "status"],
		order_by="customer asc, hostname asc",
		limit_page_length=0,
	)
	for row in rows:
		row.customer_name = row.customer and frappe.db.get_value("Customer", row.customer, "customer_name")
	return rows


# --- Schwachstellen ---


def check_versions() -> tuple[int, int]:
	rows = frappe.get_all(
		"Servicedesk Software Version",
		or_filters=[
			["checked_on", "is", "not set"],
			["checked_on", "<", add_to_date(now_datetime(), hours=-RECHECK_HOURS)],
		],
		fields=["name", "product", "version"],
		order_by="checked_on asc",
		limit=MAX_CHECKS,
	)
	if not rows:
		return 0, 0
	key = frappe.get_cached_doc("Servicedesk Settings").get_password("nvd_api_key", raise_exception=False)
	exploited, checked, failed = load_exploited(), 0, 0
	for row in rows:
		try:
			cpe = frappe.db.get_value("Servicedesk Software Product", row.product, "cpe")
			values = evaluate(query(cpe, row.version, key), cpe, row.version, exploited)
		except Exception:
			frappe.log_error(title=f"Servicedesk: {row.name} nicht geprüft")
			failed += 1
			if failed >= 5 and not checked:
				# Die NVD ist nicht erreichbar, weitere Versuche bringen nichts
				return checked, len(rows)
			continue
		frappe.db.set_value(
			"Servicedesk Software Version", row.name, {**values, "checked_on": now_datetime()}
		)
		frappe.db.set_value(
			"Servicedesk Device Software", {"software_version": row.name}, "max_score", values["max_score"]
		)
		checked += 1
		commit()
	return checked, failed


def load_exploited() -> set:
	try:
		response = requests.get(KEV, timeout=(10, 60))
		response.raise_for_status()
		return {v["cveID"] for v in response.json()["vulnerabilities"]}
	except Exception:
		frappe.log_error(title="Servicedesk: KEV-Katalog nicht erreichbar")
		return set()


def query(cpe: str, version: str, key: str | None) -> list[dict]:
	# isVulnerable ist ein Parameter ohne Wert, requests würde "isVulnerable=" senden
	url = f"{NVD}?cpeName={requests.utils.quote(f'cpe:2.3:a:{cpe}:{version}:*:*:*:*:*:*:*', safe='')}&isVulnerable"
	found, start = [], 0
	while True:
		for attempt in range(3):
			# Erlaubt sind 5 Anfragen in 30 Sekunden, mit Schlüssel 50
			pause(0.7 if key else 6.2)
			response = requests.get(
				f"{url}&resultsPerPage={PAGE}&startIndex={start}",
				headers={"apiKey": key} if key else {},
				timeout=(10, 120),
			)
			if response.status_code not in (403, 429, 503):
				break
			pause(30 * (attempt + 1))
		response.raise_for_status()
		data = response.json()
		found += [v["cve"] for v in data.get("vulnerabilities", [])]
		start += PAGE
		if start >= cint(data.get("totalResults")):
			return found


def pause(seconds: float):
	if not frappe.flags.in_test:
		time.sleep(seconds)


def evaluate(cves: list[dict], cpe: str, version: str, exploited: set) -> dict:
	hits = []
	for cve in cves:
		if cve.get("vulnStatus") == "Rejected":
			continue
		affected, fixed = is_affected(cve, cpe, version)
		if affected:
			hits.append((get_score(cve), cve["id"], cve["id"] in exploited, fixed))
	# Aktiv ausgenutzte zuerst, dann nach Schwere
	hits.sort(key=lambda h: (h[2], h[0], h[1]), reverse=True)
	fixes = [h[3] for h in hits if h[3]]
	return {
		"cve_count": len(hits),
		"max_score": max((h[0] for h in hits), default=0),
		"exploited": cint(any(h[2] for h in hits)),
		"fixed_in": max(fixes, key=parse_version) if fixes else None,
		"cves": "\n".join(
			f"{h[1]} (CVSS {h[0]:.1f}{', wird aktiv ausgenutzt' if h[2] else ''})" for h in hits[:10]
		),
	}


def is_affected(cve: dict, cpe: str, version: str) -> tuple[bool, str | None]:
	"""Prüft Produkt, Plattform und Versionsgrenzen selbst nach.

	Die NVD liefert auch Uralteinträge ohne Versionsgrenze, Einträge fremder Produkte und solche, die nur
	Android, iOS oder macOS betreffen.
	"""
	affected, fixed = False, None
	for config in cve.get("configurations", []):
		matches = [m for node in config.get("nodes", []) for m in node.get("cpeMatch", [])]
		systems = [m["criteria"].split(":")[3] for m in matches if m["criteria"].startswith("cpe:2.3:o:")]
		if config.get("operator") == "AND" and systems and "microsoft" not in systems:
			continue
		for item in matches:
			parts = split_cpe(item["criteria"])
			if not item.get("vulnerable") or parts[2] != "a" or ":".join(parts[3:5]) != cpe:
				continue
			if parts[10] not in ("*", "-", "windows") or {"esr", "classic"} & {parts[7], parts[9]}:
				continue
			if not in_range(item, parts[5], version):
				continue
			affected = True
			end = item.get("versionEndExcluding")
			if end and (not fixed or parse_version(end) > parse_version(fixed)):
				fixed = end
	return affected, fixed


def split_cpe(criteria: str) -> list[str]:
	# "\:" ist ein Doppelpunkt im Namen, kein Trenner
	return re.split(r"(?<!\\):", criteria)


def in_range(item: dict, exact: str, version: str) -> bool:
	current = parse_version(version)
	limits = {k: parse_version(v) for k, v in item.items() if k.startswith("version") and v}
	if limits:
		return (
			current >= limits.get("versionStartIncluding", ())
			and (current > limits["versionStartExcluding"] if "versionStartExcluding" in limits else True)
			and (current <= limits["versionEndIncluding"] if "versionEndIncluding" in limits else True)
			and (current < limits["versionEndExcluding"] if "versionEndExcluding" in limits else True)
		)
	return exact not in ("*", "-") and parse_version(exact) == current


def parse_version(value: str) -> tuple:
	numbers = [int(n) for n in re.findall(r"\d+", cstr(value))]
	while numbers and numbers[-1] == 0:
		numbers.pop()
	return tuple(numbers)


def get_score(cve: dict) -> float:
	"""Höchster CVSS-Wert der neuesten vorhandenen Fassung."""
	metrics = cve.get("metrics") or {}
	for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV40", "cvssMetricV2"):
		scores = [flt((m.get("cvssData") or {}).get("baseScore")) for m in metrics.get(key, [])]
		if any(scores):
			return max(scores)
	return 0.0


# --- Tickets ---


def get_findings() -> dict:
	"""Kunde -> betroffene Installationen über der eingestellten Schwelle."""
	limit = flt(frappe.db.get_single_value("Servicedesk Settings", "vuln_min_score"))
	versions = {
		v.name: v
		for v in frappe.get_all(
			"Servicedesk Software Version",
			{"cve_count": [">", 0]},
			["name", "product", "version", "max_score", "exploited", "fixed_in", "cve_count"],
			limit_page_length=0,
		)
		if v.max_score >= limit or v.exploited
	}
	hostnames = dict(
		frappe.get_all("Servicedesk Device", fields=["name", "hostname"], as_list=True, limit_page_length=0)
	)
	findings = {}
	for row in frappe.get_all(
		"Servicedesk Device Software",
		{"software_version": ["in", list(versions) or [""]]},
		["device", "customer", "software_version"],
		limit_page_length=0,
	):
		version = versions[row.software_version]
		findings.setdefault(row.customer or "", []).append(
			frappe._dict(version, hostname=hostnames.get(row.device, row.device), device=row.device)
		)
	return findings


def key_of(item) -> str:
	return f"{item.device}|{item.product}|{item.version}|{item.fixed_in or ''}"


def update_tickets() -> int:
	"""Ein offenes Ticket je Kunde, das bei jeder Prüfung auf den neuen Stand kommt."""
	findings, created = get_findings(), 0
	open_tickets = {
		t.customer or "": t.name
		for t in frappe.get_all(
			"Issue", {"sd_source": SOURCE, "sd_status": ["!=", CLOSED]}, ["name", "customer"]
		)
	}
	for customer, name in open_tickets.items():
		if customer not in findings:
			close_if_untouched(name, "Bei der letzten Prüfung wurden keine Schwachstellen mehr gefunden.")
	for customer, items in findings.items():
		keys = {key_of(i) for i in items}
		if customer in open_tickets:
			refresh_ticket(open_tickets[customer], items, keys)
		elif keys - last_closed(customer):
			create_ticket(customer, items, keys)
			created += 1
	return created


def last_closed(customer: str) -> set:
	"""Was der Techniker mit dem letzten Ticket geschlossen hat, wird 30 Tage nicht erneut gemeldet."""
	known = frappe.get_all(
		"Issue",
		{
			"sd_source": SOURCE,
			"customer": customer or ["is", "not set"],
			"sd_status": CLOSED,
			"sd_closed_on": [">", add_to_date(now_datetime(), days=-30)],
		},
		pluck="sd_findings",
	)
	return {key for value in known for key in (value or "").split("\n") if key}


def refresh_ticket(name: str, items: list, keys: set):
	issue = frappe.get_doc("Issue", name)
	new = keys - set((issue.sd_findings or "").split("\n"))
	if new or len(keys) != len((issue.sd_findings or "").split("\n")):
		issue.subject = make_subject(items)
		issue.description = make_description(items)
		issue.sd_findings = "\n".join(sorted(keys))
		issue.save(ignore_permissions=True)
	if new:
		issue.add_comment("Info", f"{len(new)} neue Funde, die Beschreibung ist aktualisiert.")


def create_ticket(customer: str, items: list, keys: set) -> str:
	issue = frappe.new_doc("Issue")
	issue.update(
		{
			"subject": make_subject(items),
			"description": make_description(items),
			"issue_type": "Task" if frappe.db.exists("Issue Type", "Task") else None,
			"customer": customer or None,
			"sd_internal": frappe.db.get_single_value("Servicedesk Settings", "vuln_internal"),
			"sd_source": SOURCE,
			"sd_findings": "\n".join(sorted(keys)),
		}
	)
	issue.insert(ignore_permissions=True)
	return issue.name


def make_subject(items: list) -> str:
	products, devices = {i.product for i in items}, {i.device for i in items}
	return (
		f"Software aktualisieren: {len(products)} {'Programm' if len(products) == 1 else 'Programme'} "
		f"auf {len(devices)} {'Gerät' if len(devices) == 1 else 'Geräten'}"
	)


def make_description(items: list) -> str:
	groups = {}
	for item in items:
		groups.setdefault(item.product, []).append(item)
	rows = []
	for product, group in sorted(
		groups.items(), key=lambda g: (-max(i.exploited for i in g[1]), -max(i.max_score for i in g[1]))
	):
		fixes = [i.fixed_in for i in group if i.fixed_in]
		target = f"mindestens {max(fixes, key=parse_version)}" if fixes else "neueste Version"
		score = f"{max(i.max_score for i in group):.1f}"
		if any(i.exploited for i in group):
			score += ", <b>wird aktiv ausgenutzt</b>"
		where = ", ".join(
			f"{escape_html(i.hostname)} ({escape_html(i.version)})"
			for i in sorted(group, key=lambda i: i.hostname)[:50]
		)
		if len(group) > 50:
			where += f" und {len(group) - 50} weitere"
		rows.append(
			f"<tr><td>{escape_html(product)}</td><td>{escape_html(target)}</td><td>{score}</td><td>{where}</td></tr>"
		)
	return (
		"<p>Diese Programme haben bekannte Sicherheitslücken und sollten aktualisiert werden.</p>"
		'<table class="table table-bordered"><tbody><tr><td><b>Programm</b></td><td><b>Aktualisieren auf</b></td>'
		f"<td><b>CVSS</b></td><td><b>Geräte</b></td></tr>{''.join(rows)}</tbody></table>"
	)
