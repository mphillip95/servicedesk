"""Daten für die Technikeransicht am Handy. Aktionen laufen über tickets, timer und checklists."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, now_datetime
from frappe.utils.html_utils import sanitize_html

from servicedesk.api.portal import get_files
from servicedesk.api.timer import entries
from servicedesk.events.issue import CLOSED, STATES, WAITING, cut_quote
from servicedesk.utils import customer_email, has_app_permission, text_to_html

PAGE = 30
VIEWS = {
	"meine": lambda: [["sd_responsible", "=", frappe.session.user]],
	"frei": lambda: [["sd_responsible", "is", "not set"]],
	"alle": lambda: [],
}


def check_access():
	if not has_app_permission():
		frappe.throw(_("Diese Ansicht ist für Techniker."), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def tickets(view: str = "meine", search: str | None = None, start: int | str = 0) -> dict:
	check_access()
	start, search = max(0, cint(start)), (search or "").strip()[:100]
	filters, or_filters = [["sd_status", "!=", CLOSED], *VIEWS.get(view, VIEWS["meine"])()], None
	if search:
		# Die Suche geht über alle Tickets, auch geschlossene
		filters, like = [], f"%{search}%"
		or_filters = [[field, "like", like] for field in ("name", "subject", "customer_name")]
	rows = frappe.get_list(
		"Issue",
		filters=filters,
		or_filters=or_filters,
		fields=[
			*("name", "subject", "customer_name", "sd_status", "issue_type", "priority", "modified"),
			*("sd_responsible", "sla_resolution_by", "agreement_status"),
		],
		order_by="modified desc",
		limit_start=start,
		limit_page_length=PAGE + 1,
	)
	now = now_datetime()
	for row in rows:
		due = row.pop("sla_resolution_by")
		paused = row.pop("agreement_status") == "Paused"
		row.overdue = bool(due and not paused and row.sd_status != CLOSED and get_datetime(due) < now)
		row.responsible_name = frappe.utils.get_fullname(row.sd_responsible) if row.sd_responsible else None
	visits = []
	if view == "meine" and not search and not start:
		visits = frappe.get_list(
			"Servicedesk Appointment",
			{
				"technician": frappe.session.user,
				"status": "Bestätigt",
				"ends_on": ["between", [now, add_days(now, 7)]],
			},
			["name", "issue", "subject", "starts_on", "address", "phone"],
			order_by="starts_on asc",
		)
	return {"tickets": rows[:PAGE], "more": len(rows) > PAGE, "visits": visits}


@frappe.whitelist(methods=["GET"])
def ticket(name: str) -> dict:
	check_access()
	doc = frappe.get_doc("Issue", name)
	doc.check_permission("read")
	return {
		**{
			field: doc.get(field)
			for field in (
				*("name", "subject", "customer", "customer_name", "issue_type", "priority", "creation"),
				*("sd_status", "sd_responsible", "sd_internal", "sd_merged_into"),
				*("sd_approval", "sd_approval_text"),
			)
		},
		"states": STATES,
		"waiting": WAITING,
		"closed": CLOSED,
		"can_write": bool(doc.has_permission("write")),
		"responsible_name": frappe.utils.get_fullname(doc.sd_responsible) if doc.sd_responsible else None,
		"contact": get_contact(doc),
		"device": doc.sd_device
		and frappe.db.get_value(
			"Servicedesk Device",
			doc.sd_device,
			["hostname", "status", "logged_in_user", "operating_system"],
			as_dict=True,
		),
		"checklist": [{"name": r.name, "text": r.text, "done": r.done} for r in doc.sd_checklist],
		"messages": get_messages(doc),
		"files": get_links("Issue", doc.name),
		"times": entries(doc.name) if frappe.has_permission("Ticket Time Entry", "read") else [],
	}


def get_contact(doc) -> dict:
	contact = (
		doc.contact
		and frappe.db.get_value("Contact", doc.contact, ["full_name", "mobile_no", "phone"], as_dict=True)
	) or frappe._dict()
	phone = contact.mobile_no or contact.phone
	if not phone and doc.customer:
		phone = frappe.db.get_value("Customer", doc.customer, "mobile_no")
	return {"name": contact.full_name, "phone": phone, "email": customer_email(doc)}


def get_links(doctype: str, name: str) -> list[dict]:
	return [
		{"name": f.name, "file_name": f.file_name, "url": frappe.db.get_value("File", f.name, "file_url")}
		for f in get_files(doctype, name)
	]


def get_messages(doc) -> list[dict]:
	"""Nachrichten mit dem Kunden und interne Notizen in einer Reihe."""
	link = {"reference_doctype": "Issue", "reference_name": doc.name}
	rows = [
		{
			"kind": "kunde" if comm.sent_or_received == "Received" else "wir",
			"author": comm.sender_full_name or comm.sender,
			"creation": comm.creation,
			"content": sanitize_html(cut_quote(comm.content), always_sanitize=True),
			"files": get_links("Communication", comm.name),
		}
		for comm in frappe.get_all(
			"Communication",
			{**link, "communication_type": "Communication"},
			["name", "sender", "sender_full_name", "sent_or_received", "content", "creation"],
			limit_page_length=0,
		)
	]
	rows += [
		{
			"kind": "intern",
			"author": note.comment_by or note.owner,
			"creation": note.creation,
			"content": sanitize_html(note.content or "", always_sanitize=True),
			"files": [],
		}
		for note in frappe.get_all(
			"Comment",
			{**link, "comment_type": "Comment"},
			["comment_by", "owner", "content", "creation"],
			limit_page_length=0,
		)
	]
	rows.sort(key=lambda r: r["creation"])
	plain = frappe.utils.strip_html(doc.description or "").strip()
	if plain and not any(frappe.utils.strip_html(r["content"]).strip() == plain for r in rows):
		rows.insert(
			0,
			{
				"kind": "kunde",
				"author": frappe.utils.get_fullname(doc.raised_by) if doc.raised_by else "",
				"creation": doc.creation,
				"content": sanitize_html(doc.description, always_sanitize=True),
				"files": [],
			},
		)
	return rows


@frappe.whitelist(methods=["POST"])
def note(issue: str, text: str) -> None:
	check_access()
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	if not text.strip():
		frappe.throw(_("Die Notiz ist leer."))
	doc.add_comment("Comment", text_to_html(text))


@frappe.whitelist(methods=["GET"])
def options() -> dict:
	check_access()
	return {
		"types": frappe.get_all("Issue Type", pluck="name", order_by="name"),
		"priorities": frappe.get_all("Issue Priority", pluck="name", order_by="creation"),
	}


@frappe.whitelist(methods=["GET"])
def customers(search: str) -> list[dict]:
	check_access()
	like = f"%{search.strip()[:100]}%"
	names = frappe.get_list(
		"Customer",
		filters={"disabled": 0},
		or_filters=[["name", "like", like], ["customer_name", "like", like]],
		pluck="name",
		order_by="customer_name asc",
		limit_page_length=10,
	)
	# Das Support Team darf Kunden nur auswählen, get_list lässt den Firmennamen dann weg
	return frappe.get_all(
		"Customer", {"name": ["in", names or [""]]}, ["name", "customer_name"], order_by="customer_name asc"
	)


@frappe.whitelist(methods=["POST"])
def create(
	subject: str,
	description: str = "",
	customer: str | None = None,
	issue_type: str | None = None,
	priority: str | None = None,
	take: int | str = 1,
) -> str:
	check_access()
	if not subject.strip():
		frappe.throw(_("Bitte einen Betreff angeben."))
	doc = frappe.new_doc("Issue")
	doc.update(
		{
			"subject": subject.strip()[:140],
			"description": text_to_html(description) if description.strip() else None,
			"customer": customer or None,
			"issue_type": issue_type or None,
			"priority": priority or None,
			"sd_responsible": frappe.session.user if cint(take) else None,
		}
	)
	doc.insert()
	return doc.name
