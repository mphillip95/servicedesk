import frappe
from frappe import _
from frappe.utils import escape_html, validate_email_address
from frappe.utils.html_utils import sanitize_html

from servicedesk import approval
from servicedesk.events.issue import CLOSED, STATES, WAITING
from servicedesk.utils import customer_email, mail_customer, portal_users, text_to_html


@frappe.whitelist(methods=["POST"])
def take(issue: str) -> None:
	"""Ticket übernehmen."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	doc.sd_responsible = frappe.session.user
	doc.save()


@frappe.whitelist(methods=["POST"])
def set_status(issue: str, status: str, linked: int | str = 0) -> None:
	"""linked=1 schließt auch die verknüpften Tickets."""
	if status not in STATES:
		frappe.throw(_("Unbekannter Status"))
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	doc.sd_status = status
	doc.save()
	if status == CLOSED and frappe.utils.cint(linked):
		for name in open_children(issue):
			child = frappe.get_doc("Issue", name)
			child.check_permission("write")
			child.sd_status = CLOSED
			child.save()


def open_children(issue: str) -> list[str]:
	return frappe.get_all("Issue", {"sd_parent": issue, "sd_status": ["!=", CLOSED]}, pluck="name")


@frappe.whitelist(methods=["GET"])
def context(issue: str) -> dict:
	"""Alles, was das Ticketformular neben den eigenen Feldern anzeigt."""
	from servicedesk import contracts

	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("read")
	contract = contracts.find(doc.customer, frappe.utils.nowdate(), doc.issue_type)
	return {
		"email": customer_email(doc),
		"children": frappe.get_list(
			"Issue",
			filters={"sd_parent": issue},
			fields=["name", "subject", "sd_status", "customer_name"],
			order_by="creation asc",
			limit_page_length=0,
		),
		"appointments": frappe.get_all(
			"Servicedesk Appointment",
			{"issue": issue, "status": "Bestätigt"},
			["name", "starts_on", "ends_on", "technician"],
			order_by="starts_on asc",
		),
		"contract": contracts.status(contract, frappe.utils.nowdate()) if contract else None,
	}


@frappe.whitelist(methods=["GET"])
def render_text_block(issue: str, block: str) -> str:
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("read")
	text = frappe.get_doc("Servicedesk Text Block", block)
	text.check_permission("read")
	contact = doc.contact and frappe.db.get_value("Contact", doc.contact, "full_name")
	email = customer_email(doc)
	content = text.content or ""
	for key, value in {
		"ticket": doc.name,
		"betreff": doc.subject,
		"kunde": doc.customer_name or doc.customer,
		"ansprechpartner": contact or (email and frappe.db.get_value("User", email, "full_name")) or "",
		"techniker": frappe.utils.get_fullname(),
	}.items():
		content = content.replace("{" + key + "}", escape_html(value or ""))
	return sanitize_html(content, always_sanitize=True)


@frappe.whitelist(methods=["POST"])
def request_approval(issue: str, text: str) -> dict:
	"""Schickt dem Kunden zur Freigabe, was gemacht werden soll."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	if not text.strip():
		frappe.throw(_("Bitte beschreiben, was freigegeben werden soll."))
	if doc.sd_internal:
		frappe.throw(_("Das Ticket ist im Portal verborgen, der Kunde kann es nicht freigeben."))
	approval.request(doc, text.strip())
	doc.sd_status = WAITING
	doc.flags.sd_no_mail = True
	doc.save()
	content = (
		f"<p><b>Bitte um Ihre Freigabe:</b></p>{text_to_html(text)}"
		"<p>Sie können im Kundenportal freigeben oder ablehnen.</p>"
	)
	comm = add_message(doc, content, True)
	return {"email_error": mail_customer(doc, content, communication=comm.name, auto=False)}


@frappe.whitelist(methods=["POST"])
def decide(issue: str, approved: int | str, note: str | None = None) -> None:
	"""Freigabe durch das eigene Team, auch für das eigene Ticket."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	approval.record(doc, bool(frappe.utils.cint(approved)), note)
	doc.save()
	doc.add_comment("Info", approval.describe(doc))


@frappe.whitelist(methods=["POST"])
def reply(
	issue: str,
	content: str,
	send_email: int | str = 1,
	close: int | str = 0,
	files: list | str | None = None,
	wait: int | str = 0,
	linked: int | str = 0,
) -> dict:
	"""Antwort an den Kunden: erscheint im Portal und geht auf Wunsch zusätzlich per E-Mail hinaus."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	content = sanitize_html(content, always_sanitize=True)
	if not frappe.utils.strip_html(content).strip() and "<img" not in content:
		frappe.throw(_("Die Antwort ist leer."))

	send, warnings = frappe.utils.cint(send_email), []
	comm = add_message(doc, content, send)
	attachments = release_files(doc, comm, frappe.parse_json(files) if files else [])
	finish_reply(doc.name, close, wait)
	if send:
		warnings.append(mail_customer(doc, content, comm.name, attachments, auto=False))

	if frappe.utils.cint(linked):
		# Anhänge gehören zu diesem Ticket und gehen nicht an andere Kunden
		for name in open_children(issue):
			child = frappe.get_doc("Issue", name)
			child.check_permission("write")
			if child.sd_internal:
				continue
			child_comm = add_message(child, content, send)
			finish_reply(name, close, wait)
			if send:
				warning = mail_customer(child, content, child_comm.name, auto=False)
				warnings.append(warning and f"{name}: {warning}")
	return {"communication": comm.name, "email_error": " ".join(filter(None, warnings)) or None}


def add_message(doc, content: str, by_email):
	comm = frappe.new_doc("Communication")
	comm.update(
		{
			"communication_type": "Communication",
			"communication_medium": "Email" if by_email else "Other",
			"sent_or_received": "Sent",
			"subject": doc.subject,
			"sender": frappe.db.get_value("User", frappe.session.user, "email"),
			"sender_full_name": frappe.utils.get_fullname(),
			# Ohne eindeutige Adresse gilt die Nachricht allen Portalzugängen, sonst bliebe sie dort unsichtbar
			"recipients": customer_email(doc) or ", ".join(portal_users(doc.customer)),
			"content": content,
			"reference_doctype": "Issue",
			"reference_name": doc.name,
		}
	)
	comm.insert(ignore_permissions=True)
	return comm


def finish_reply(name: str, close, wait):
	target = CLOSED if frappe.utils.cint(close) else WAITING if frappe.utils.cint(wait) else None
	if not target:
		return
	doc = frappe.get_doc("Issue", name)
	doc.sd_status = target
	# Der Kunde bekommt diese Antwort, eine zweite Mail zum Status wäre doppelt
	doc.flags.sd_no_mail = True
	doc.save()


def release_files(issue, comm, names: list) -> list[dict]:
	"""Nur ausdrücklich ausgewählte Anhänge werden für den Kunden sichtbar."""
	attachments = []
	for name in names:
		source = frappe.db.get_value(
			"File",
			{"name": name, "attached_to_doctype": "Issue", "attached_to_name": issue.name},
			["file_name", "file_url", "is_private"],
			as_dict=True,
		)
		if not source:
			frappe.throw(_("Der Anhang gehört nicht zu diesem Ticket."))
		copy = frappe.new_doc("File")
		copy.update(
			{
				**source,
				"attached_to_doctype": "Communication",
				"attached_to_name": comm.name,
				"folder": "Home/Attachments",
			}
		)
		copy.insert(ignore_permissions=True)
		attachments.append({"fid": copy.name})
	return attachments


@frappe.whitelist(methods=["POST"])
def create_portal_access(
	customer: str, email: str, first_name: str, last_name: str | None = None, send_welcome: int | str = 1
) -> dict:
	"""Legt einen Portalbenutzer an und hängt ihn an den bestehenden ERPNext-Kunden."""
	frappe.only_for("System Manager")
	doc = frappe.get_doc("Customer", customer)
	doc.check_permission("write")
	email = validate_email_address(email.strip().lower(), throw=True)

	created = False
	user_type = frappe.db.get_value("User", email, "user_type")
	if user_type == "System User":
		frappe.throw(
			_("{0} ist ein interner Benutzer und kann kein Kundenzugang werden.").format(escape_html(email))
		)
	if not user_type:
		user = frappe.new_doc("User")
		user.update(
			{
				"email": email,
				"first_name": first_name,
				"last_name": last_name,
				"user_type": "Website User",
				"send_welcome_email": frappe.utils.cint(send_welcome),
			}
		)
		user.append("roles", {"role": "Customer"})
		user.insert()
		created = True
	if email not in [p.user for p in doc.portal_users]:
		doc.append("portal_users", {"user": email})
		doc.save()
	return {"user": email, "created": created}
