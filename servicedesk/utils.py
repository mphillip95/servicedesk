import frappe
from frappe import _
from frappe.utils import escape_html

SUPPORT_ROLE = "Support Team"
DONE = ("Resolved", "Closed")


def settings():
	return frappe.get_cached_doc("Servicedesk Settings")


def has_app_permission() -> bool:
	return bool({SUPPORT_ROLE, "System Manager"} & set(frappe.get_roles()))


def is_manager(user: str | None = None) -> bool:
	return bool({"System Manager", "Projects Manager"} & set(frappe.get_roles(user)))


def text_to_html(text: str) -> str:
	"""Kundeneingaben sind reiner Text, HTML darin wird angezeigt statt ausgeführt."""
	return "<p>" + escape_html(text.strip()).replace("\r\n", "\n").replace("\n", "<br>") + "</p>"


def notify(users, subject: str, issue: str):
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = [u for u in set(users) if u and u not in (frappe.session.user, "Guest")]
	if not users:
		return
	enqueue_create_notification(
		users,
		{
			"type": "Alert",
			"document_type": "Issue",
			"document_name": issue,
			"subject": subject,
			"from_user": frappe.session.user,
		},
	)


def support_users() -> list[str]:
	members = frappe.get_all(
		"Has Role", filters={"role": SUPPORT_ROLE, "parenttype": "User"}, pluck="parent", distinct=True
	)
	if not members:
		return []
	return frappe.get_all(
		"User",
		filters={"name": ["in", members], "enabled": 1, "user_type": "System User"},
		pluck="name",
	)


def mail_customer(issue, message: str, communication: str | None = None, attachments=None) -> str | None:
	"""Mail an den Kunden. Liefert bei Misserfolg den Grund, damit die Antwort selbst nie verloren geht."""
	recipient = issue.raised_by or (
		issue.contact and frappe.db.get_value("Contact", issue.contact, "email_id")
	)
	if not recipient:
		return _("Am Ticket ist keine E-Mail-Adresse des Kunden hinterlegt.")

	frappe.db.savepoint("sd_mail")
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		link = ""
		if frappe.db.exists("User", recipient):
			url = frappe.utils.get_url(f"/servicedesk/ticket?name={frappe.utils.quoted(issue.name)}")
			link = f'<p><a href="{url}">Ticket {escape_html(issue.name)} im Kundenportal öffnen</a></p>'
		frappe.sendmail(
			recipients=[recipient],
			# "(#Name)" ordnet Antworten per E-Mail wieder diesem Ticket zu
			subject=f"Re: {issue.subject} (#{issue.name})",
			message=message + link,
			reference_doctype="Issue",
			reference_name=issue.name,
			communication=communication,
			attachments=attachments or [],
		)
	except Exception as e:
		frappe.db.rollback(save_point="sd_mail")
		frappe.log_error(title="Servicedesk: E-Mail an Kunden fehlgeschlagen")
		return frappe.utils.strip_html(str(e)) or type(e).__name__
	finally:
		frappe.flags.mute_messages = muted
	return None
