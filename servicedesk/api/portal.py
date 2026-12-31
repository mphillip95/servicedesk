"""Kundenportal. Jeder Zugriff läuft über get_ticket(), das die Zugehörigkeit zum Kunden prüft."""

import os
from email.utils import parseaddr

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, split_emails, strip_html
from frappe.utils.html_utils import sanitize_html

from servicedesk import appointments, approval, contracts
from servicedesk.events.issue import CLOSED, WAITING, cut_quote, get_participants, open_state, preview
from servicedesk.integrations.m365 import CalendarError
from servicedesk.utils import notify, settings, support_users, text_to_html

ALLOWED_EXTENSIONS = {
	*("png", "jpg", "jpeg", "gif", "webp", "heic", "pdf", "txt", "log", "csv", "zip", "eml", "msg"),
	*("doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "mp4", "mov"),
}
MAX_FILES = 20
PAGE = 20


def require_login() -> str:
	if frappe.session.user == "Guest":
		frappe.throw(_("Bitte melden Sie sich an."), frappe.PermissionError)
	return frappe.session.user


def get_customers(user: str | None = None) -> list[str]:
	"""Kunden aus dem ERPNext-Kundenstamm, bei denen dieser Benutzer als Portalbenutzer eingetragen ist."""
	names = frappe.get_all(
		"Portal User", {"user": user or frappe.session.user, "parenttype": "Customer"}, pluck="parent"
	)
	if not names:
		return []
	return frappe.get_all("Customer", {"name": ["in", names], "disabled": 0}, pluck="name", order_by="name")


def get_ticket(name: str):
	user = require_login()
	row = frappe.db.get_value("Issue", name, ["name", "customer", "raised_by", "sd_internal"], as_dict=True)
	# Fremde und nicht vorhandene Tickets liefern dieselbe Meldung, sonst ließen sich Nummern ausprobieren
	if (
		not row
		or row.sd_internal
		or not (row.raised_by == user or (row.customer and row.customer in get_customers(user)))
	):
		frappe.throw(
			_("Dieses Ticket gibt es nicht oder es gehört nicht zu Ihrem Zugang."), frappe.PermissionError
		)
	return frappe.get_doc("Issue", row.name)


def list_tickets(state: str = "offen", search: str | None = None, start: int = 0) -> dict:
	user = require_login()
	customers = get_customers(user)
	filters = [["sd_status", "=" if state == "geschlossen" else "!=", CLOSED]]
	if state == "alle":
		filters = []
	filters.append(["sd_internal", "=", 0])
	access = [["raised_by", "=", user]]
	if customers:
		access.append(["customer", "in", customers])
	# Zugriff zuerst als feste Namensliste, damit die Suche ihn nicht aufweichen kann
	names = frappe.get_all("Issue", or_filters=access, pluck="name", limit_page_length=0)
	filters.append(["name", "in", names or [""]])
	or_filters = None
	if search:
		like = f"%{search.strip()[:100]}%"
		or_filters = [["subject", "like", like], ["name", "like", like]]
	rows = frappe.get_all(
		"Issue",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"subject",
			"sd_status",
			"issue_type",
			"priority",
			"raised_by",
			"sd_responsible",
			"creation",
			"modified",
		],
		order_by="modified desc",
		limit_start=max(0, cint(start)),
		limit_page_length=PAGE + 1,
	)
	for row in rows:
		row.responsible_name = frappe.utils.get_fullname(row.sd_responsible) if row.sd_responsible else None
	return {"tickets": rows[:PAGE], "more": len(rows) > PAGE}


def get_thread(issue) -> list[dict]:
	"""Nachrichten zwischen Kunde und Support.

	Kommentare sind intern. Auch E-Mails an oder von Dritten (z. B. Lieferanten) am selben Ticket
	bleiben draußen, sichtbar ist nur, was vom Kunden kam oder an ihn ging.
	"""
	participants = get_participants(issue)
	thread = []
	for comm in frappe.get_all(
		"Communication",
		filters={
			"reference_doctype": "Issue",
			"reference_name": issue.name,
			"communication_type": "Communication",
		},
		fields=[
			"name",
			"sender",
			"sender_full_name",
			"recipients",
			"cc",
			"sent_or_received",
			"content",
			"creation",
		],
		order_by="creation asc",
		limit_page_length=0,
	):
		received = comm.sent_or_received == "Received"
		# Einzeln zerlegen: neuere Python-Versionen verwerfen sonst die ganze Liste, wenn sie mit Komma endet
		fields = [comm.sender] if received else [comm.recipients, comm.cc]
		addresses = {parseaddr(a)[1].lower() for f in fields if f for a in split_emails(f)}
		if not addresses & participants:
			continue
		thread.append(
			{
				"name": comm.name,
				"from_customer": received,
				"author": comm.sender_full_name or comm.sender,
				"content": sanitize_html(
					cut_quote(comm.content) if received else comm.content or "", always_sanitize=True
				),
				"creation": comm.creation,
				"files": get_files("Communication", comm.name),
			}
		)
	plain = strip_html(issue.description or "").strip()
	if plain and not any(strip_html(m["content"]).strip() == plain for m in thread):
		thread.insert(
			0,
			{
				"name": None,
				"from_customer": True,
				"author": frappe.utils.get_fullname(issue.raised_by) if issue.raised_by else "",
				"content": sanitize_html(issue.description, always_sanitize=True),
				"creation": issue.creation,
				"files": [],
			},
		)
	return thread


def get_files(doctype: str, name: str) -> list[dict]:
	return frappe.get_all(
		"File",
		{"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0},
		["name", "file_name", "file_size", "owner"],
		order_by="creation asc",
	)


def get_customer_files(issue) -> list[dict]:
	"""Direkt am Ticket hängende Dateien nur, wenn der Kunde sie selbst hochgeladen hat."""
	participants = get_participants(issue)
	return [f for f in get_files("Issue", issue.name) if (f.owner or "").lower() in participants]


def get_form_options() -> dict:
	customers = get_customers()
	devices = []
	if customers and settings().portal_devices:
		devices = frappe.get_all(
			"Servicedesk Device",
			{"customer": ["in", customers], "active": 1},
			["name", "hostname", "description", "customer"],
			order_by="hostname",
			limit_page_length=0,
		)
	return {
		"customers": frappe.get_all(
			"Customer", {"name": ["in", customers or [""]]}, ["name", "customer_name"]
		),
		"devices": devices,
		"types": frappe.get_all("Issue Type", {"sd_portal": 1}, pluck="name", order_by="name"),
		"priorities": frappe.get_all("Issue Priority", pluck="name", order_by="creation"),
	}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=3600, ip_based=False, user_based=True)
def create_ticket(
	subject: str,
	description: str,
	issue_type: str | None = None,
	priority: str | None = None,
	device: str | None = None,
	customer: str | None = None,
) -> str:
	user = require_login()
	subject, description = subject.strip(), description.strip()
	if not subject or not description:
		frappe.throw(_("Bitte Betreff und Beschreibung ausfüllen."))

	customers = get_customers(user)
	if customer and customer not in customers:
		frappe.throw(_("Dieser Kunde gehört nicht zu Ihrem Zugang."), frappe.PermissionError)
	if not customer:
		if len(customers) > 1:
			frappe.throw(_("Bitte wählen Sie, für welche Firma das Ticket ist."))
		if not customers:
			frappe.throw(_("Ihr Zugang ist noch keinem Kunden zugeordnet. Bitte melden Sie sich bei uns."))
		customer = customers[0]
	if issue_type and not frappe.db.get_value("Issue Type", issue_type, "sd_portal"):
		frappe.throw(_("Diese Ticketart steht nicht zur Auswahl."))
	if device:
		allowed = settings().portal_devices and frappe.db.exists(
			"Servicedesk Device", {"name": device, "customer": customer, "active": 1}
		)
		if not allowed:
			frappe.throw(_("Dieses Gerät steht nicht zur Auswahl."), frappe.PermissionError)

	issue = frappe.new_doc("Issue")
	issue.update(
		{
			"subject": subject[:140],
			"description": text_to_html(description),
			"issue_type": issue_type or None,
			"priority": priority or None,
			"sd_device": device or None,
			"raised_by": user,
			"via_customer_portal": 1,
		}
	)
	issue.flags.sd_portal_customer = customer
	issue.insert(ignore_permissions=True)
	return issue.name


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=120, seconds=3600, ip_based=False, user_based=True)
def reply(ticket: str, message: str) -> str:
	"""Antwort des Kunden. Ein geschlossenes Ticket geht dadurch wieder auf."""
	issue = get_ticket(ticket)
	if issue.sd_merged_into:
		frappe.throw(
			_("Dieses Ticket wurde mit {0} zusammengeführt. Bitte antworten Sie dort.").format(
				issue.sd_merged_into
			)
		)
	if not message.strip():
		frappe.throw(_("Die Nachricht ist leer."))
	comm = frappe.new_doc("Communication")
	comm.update(
		{
			"communication_type": "Communication",
			"communication_medium": "Other",
			"sent_or_received": "Received",
			"subject": issue.subject,
			"sender": frappe.session.user,
			"sender_full_name": frappe.utils.get_fullname(),
			"content": text_to_html(message),
			"status": "Linked",
			"reference_doctype": "Issue",
			"reference_name": issue.name,
		}
	)
	comm.insert(ignore_permissions=True)

	issue = frappe.get_doc("Issue", issue.name)
	waiting = issue.sd_status in (CLOSED, WAITING)
	if waiting or issue.status != "Open":
		save_status(issue, open_state(issue.sd_responsible) if waiting else issue.sd_status)
	return comm.name


@frappe.whitelist(methods=["POST"])
def close(ticket: str) -> None:
	issue = get_ticket(ticket)
	if issue.sd_status != CLOSED:
		save_status(issue, CLOSED)
		issue.add_comment("Info", _("vom Kunden im Portal geschlossen"))


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=3600, ip_based=False, user_based=True)
def decide(ticket: str, approved: int | str, note: str | None = None) -> None:
	"""Kunde gibt eine Änderung frei oder lehnt sie ab."""
	issue = get_ticket(ticket)
	if issue.sd_approval != approval.PENDING or not issue.sd_approval_requested:
		frappe.throw(_("Hier ist gerade nichts freizugeben. Bitte laden Sie die Seite neu."))
	approved = bool(cint(approved))
	if not approved and not (note or "").strip():
		frappe.throw(_("Bitte schreiben Sie kurz dazu, was nicht passt."))
	approval.record(issue, approved, (note or "")[:1000])
	save_status(issue, issue.sd_status)
	issue.add_comment("Info", f"{approval.describe(issue)} (im Kundenportal)")
	notify(
		[issue.sd_responsible] if issue.sd_responsible else support_users(),
		f"{issue.name} {'freigegeben' if approved else 'abgelehnt'}: {frappe.utils.escape_html(issue.subject)}",
		issue.name,
		preview(frappe.utils.escape_html(issue.sd_approval_note or "")),
	)


def get_contracts() -> list[dict]:
	"""Stand der Stundenkontingente für die Startseite des Portals."""
	today, result = frappe.utils.nowdate(), []
	customers = get_customers()
	if not customers:
		return result
	for name in frappe.get_all(
		"Servicedesk Contract",
		{"customer": ["in", customers], "active": 1, "show_in_portal": 1, "start_date": ["<=", today]},
		pluck="name",
	):
		contract = frappe.get_cached_doc("Servicedesk Contract", name)
		if not contract.end_date or frappe.utils.getdate(contract.end_date) >= frappe.utils.getdate(today):
			result.append(contracts.status(contract, today))
	return result


def get_slots(issue) -> dict:
	"""Freie Termine nach Tagen. Ohne Verbindung zum Kalender gibt es keine Auswahl."""
	if not appointments.booking_open(issue):
		return {"open": False, "days": []}
	try:
		slots = appointments.get_slots()
	except (CalendarError, frappe.DoesNotExistError):
		frappe.log_error(title="Servicedesk: Kalender nicht erreichbar")
		return {"open": True, "error": True, "days": []}
	days = {}
	for slot in slots:
		days.setdefault(slot.date(), []).append(slot)
	return {"open": True, "days": [{"day": day, "slots": times} for day, times in days.items()]}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=3600, ip_based=False, user_based=True)
def book_appointment(ticket: str, start: str, address: str, phone: str = "", note: str = "") -> str:
	issue = get_ticket(ticket)
	doc = appointments.book(issue, start, address, phone, note)
	issue = frappe.get_doc("Issue", issue.name)
	if issue.sd_status == WAITING:
		save_status(issue, open_state(issue.sd_responsible))
	return doc.name


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=3600, ip_based=False, user_based=True)
def cancel_appointment(ticket: str) -> None:
	doc = appointments.current(get_ticket(ticket).name)
	if not doc:
		frappe.throw(_("Zu diesem Ticket gibt es keinen Termin."))
	if not appointments.can_cancel(doc):
		frappe.throw(_("So kurzfristig können Sie nicht mehr online absagen. Bitte rufen Sie uns an."))
	doc.status = appointments.CANCELLED
	doc.save(ignore_permissions=True)


def save_status(issue, status: str):
	issue.flags.sd_portal_status = status
	issue.flags.sd_portal_customer = issue.customer
	issue.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=3600, ip_based=False, user_based=True)
def upload(ticket: str, communication: str | None = None) -> str:
	issue = get_ticket(ticket)
	uploaded = frappe.request.files.get("file") if frappe.request else None
	if not uploaded:
		frappe.throw(_("Keine Datei erhalten."))
	return store_file(issue, uploaded.filename, uploaded.stream.read(), communication)


def store_file(issue, filename: str, content: bytes, communication: str | None = None) -> str:
	filename = os.path.basename((filename or "").replace("\\", "/"))[:120]
	if filename.rpartition(".")[2].lower() not in ALLOWED_EXTENSIONS or "." not in filename:
		frappe.throw(_("Dieser Dateityp ist nicht erlaubt: {0}").format(frappe.utils.escape_html(filename)))
	target = ("Issue", issue.name)
	if communication:
		own = frappe.db.exists(
			"Communication",
			{
				"name": communication,
				"reference_doctype": "Issue",
				"reference_name": issue.name,
				"sender": frappe.session.user,
				"sent_or_received": "Received",
			},
		)
		if not own:
			frappe.throw(_("Die Nachricht gehört nicht zu Ihrem Zugang."), frappe.PermissionError)
		target = ("Communication", communication)
	if len(get_files(*target)) >= MAX_FILES:
		frappe.throw(_("Mehr als {0} Dateien sind nicht möglich.").format(MAX_FILES))

	doc = frappe.new_doc("File")
	doc.update(
		{
			"file_name": filename,
			"content": content,
			"is_private": 1,
			"attached_to_doctype": target[0],
			"attached_to_name": target[1],
			"folder": "Home/Attachments",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


@frappe.whitelist(methods=["GET"])
def download(ticket: str, file: str) -> None:
	issue = get_ticket(ticket)
	visible = {f["name"] for f in get_customer_files(issue)}
	for message in get_thread(issue):
		visible |= {f["name"] for f in message["files"]}
	if file not in visible:
		frappe.throw(_("Diese Datei ist nicht freigegeben."), frappe.PermissionError)
	doc = frappe.get_doc("File", file)
	frappe.local.response.filename = doc.file_name
	frappe.local.response.filecontent = doc.get_content()
	frappe.local.response.type = "download"
	frappe.local.response.display_content_as = "attachment"
