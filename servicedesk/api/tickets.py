import frappe
from frappe import _
from frappe.utils import escape_html, validate_email_address
from frappe.utils.html_utils import sanitize_html

from servicedesk.events.issue import ASSIGNED, CLOSED, NEW, WORKING
from servicedesk.utils import mail_customer


@frappe.whitelist(methods=["POST"])
def take(issue: str) -> None:
	"""Ticket übernehmen."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	doc.sd_responsible = frappe.session.user
	doc.save()


@frappe.whitelist(methods=["POST"])
def set_status(issue: str, status: str) -> None:
	if status not in (NEW, ASSIGNED, WORKING, CLOSED):
		frappe.throw(_("Unbekannter Status"))
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	doc.sd_status = status
	doc.save()


@frappe.whitelist(methods=["POST"])
def reply(
	issue: str,
	content: str,
	send_email: int | str = 1,
	close: int | str = 0,
	files: list | str | None = None,
) -> dict:
	"""Antwort an den Kunden: erscheint im Portal und geht auf Wunsch zusätzlich per E-Mail hinaus."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	content = sanitize_html(content, always_sanitize=True)
	if not frappe.utils.strip_html(content).strip() and "<img" not in content:
		frappe.throw(_("Die Antwort ist leer."))

	comm = frappe.new_doc("Communication")
	comm.update(
		{
			"communication_type": "Communication",
			"communication_medium": "Email" if frappe.utils.cint(send_email) else "Other",
			"sent_or_received": "Sent",
			"subject": doc.subject,
			"sender": frappe.db.get_value("User", frappe.session.user, "email"),
			"sender_full_name": frappe.utils.get_fullname(),
			"recipients": doc.raised_by,
			"content": content,
			"reference_doctype": "Issue",
			"reference_name": doc.name,
		}
	)
	comm.insert(ignore_permissions=True)
	attachments = release_files(doc, comm, frappe.parse_json(files) if files else [])

	doc.reload()
	if frappe.utils.cint(close):
		doc.sd_status = CLOSED
		# Der Kunde bekommt diese Antwort, eine zweite Mail zum Schließen wäre doppelt
		doc.flags.sd_portal_status = CLOSED
		doc.save()

	warning = None
	if frappe.utils.cint(send_email):
		warning = mail_customer(doc, content, communication=comm.name, attachments=attachments)
	return {"communication": comm.name, "email_error": warning}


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
