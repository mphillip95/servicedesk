"""Domains, Zertifikate, Lizenzen, Garantien und eigene Wartungsverträge: rechtzeitig ein Ticket."""

import socket
import ssl

import frappe
from cryptography import x509
from frappe.utils import add_days, cint, date_diff, escape_html, formatdate, getdate, nowdate

from servicedesk.recurring import make_ticket

SOURCE = "Ablaufüberwachung"


def run():
	for name in frappe.get_all("Servicedesk Expiry", {"active": 1, "host": ["is", "set"]}, pluck="name"):
		guarded(refresh_certificate, name)
	for name in frappe.get_all(
		"Servicedesk Expiry", {"active": 1, "expires_on": ["is", "set"]}, pluck="name"
	):
		guarded(check, name)
	for name in frappe.get_all(
		"Servicedesk Contract",
		{"active": 1, "end_date": ["is", "set"], "notice_days": [">", 0]},
		pluck="name",
	):
		guarded(check_contract, name)


def guarded(action, name: str):
	frappe.db.savepoint("sd_expiry")
	try:
		action(name)
	except Exception:
		frappe.db.rollback(save_point="sd_expiry")
		frappe.log_error(title=f"Servicedesk: Ablaufprüfung für {name} fehlgeschlagen")


def due(date, days) -> bool:
	return getdate(date) <= getdate(add_days(nowdate(), cint(days)))


def same(noted, date) -> bool:
	return bool(noted) and getdate(noted) == getdate(date)


def when(date) -> str:
	left = date_diff(date, nowdate())
	return (
		f"läuft am {formatdate(date, 'dd.MM.yyyy')} ab"
		if left >= 0
		else (f"ist am {formatdate(date, 'dd.MM.yyyy')} abgelaufen")
	)


def check(name: str):
	doc = frappe.get_doc("Servicedesk Expiry", name)
	# Je Ablaufdatum genau ein Ticket. Nach der Verlängerung beginnt die Überwachung mit dem neuen Datum neu
	if not due(doc.expires_on, doc.lead_days) or same(doc.ticketed_for, doc.expires_on):
		return
	issue = make_ticket(
		SOURCE,
		subject=f"{doc.kind} {doc.title} {when(doc.expires_on)}"[:140],
		description=f"<p>{escape_html(doc.kind)} <b>{escape_html(doc.title)}</b> {when(doc.expires_on)}.</p>"
		+ (f"<p>{escape_html(doc.notes)}</p>" if doc.notes else "")
		+ f"<p>Nach der Verlängerung bitte das neue Datum bei {escape_html(doc.name)} eintragen.</p>",
		customer=doc.customer,
		sd_device=doc.device,
		sd_responsible=doc.responsible,
		sd_internal=doc.internal,
		issue_type="Task",
	)
	doc.db_set({"last_issue": issue, "ticketed_for": doc.expires_on})


def check_contract(name: str):
	doc = frappe.get_doc("Servicedesk Contract", name)
	if not due(doc.end_date, doc.notice_days) or same(doc.noticed_for, doc.end_date):
		return
	make_ticket(
		SOURCE,
		subject=f"Wartungsvertrag {doc.title} {when(doc.end_date)}"[:140],
		description=f"<p>Der Vertrag {escape_html(doc.name)} {when(doc.end_date)}. Bitte Verlängerung klären.</p>",
		customer=doc.customer,
		sd_internal=1,
		issue_type="Task",
	)
	doc.db_set("noticed_for", doc.end_date, update_modified=False)


def split_host(value: str) -> tuple[str, int]:
	value = value.strip().removeprefix("https://").split("/")[0]
	host, _sep, port = value.partition(":")
	return host, cint(port) or 443


def read_certificate(value: str):
	"""Liest das Ablaufdatum. Auch abgelaufene oder selbst ausgestellte Zertifikate sollen lesbar sein."""
	host, port = split_host(value)
	context = ssl.create_default_context()
	context.check_hostname = False
	context.verify_mode = ssl.CERT_NONE
	with socket.create_connection((host, port), timeout=10) as raw:
		with context.wrap_socket(raw, server_hostname=host) as connection:
			certificate = x509.load_der_x509_certificate(connection.getpeercert(binary_form=True))
	return certificate.not_valid_after.date()


def refresh_certificate(name: str):
	doc = frappe.get_doc("Servicedesk Expiry", name)
	if doc.kind != "Zertifikat":
		return
	try:
		values = {"expires_on": read_certificate(doc.host), "check_error": None}
	except (OSError, ValueError) as e:
		values = {"check_error": f"{doc.host} ist nicht erreichbar: {e}"[:500]}
	doc.db_set(values, update_modified=False)
