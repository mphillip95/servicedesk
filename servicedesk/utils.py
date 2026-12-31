import inspect
from email.utils import formataddr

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


# Alles unterhalb dieser Zeile in einer Kundenantwort ist das Zitat unserer eigenen Mail
REPLY_MARKER = "Bitte antworten Sie oberhalb dieser Zeile"


def notify(users, subject: str, issue: str, content: str = ""):
	"""Hinweis in ERPNext und, falls eingeschaltet, zusätzlich per E-Mail. subject und content sind HTML."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = [u for u in set(users) if u and u not in (frappe.session.user, "Guest", "Administrator")]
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
	if settings().mail_staff:
		url = frappe.utils.get_url_to_form("Issue", issue)
		body = (
			f'<p>{subject}</p>{content}<p><a href="{url}">Ticket öffnen</a></p>'
			"<p><small>Antworten auf diese Nachricht bleiben intern, der Kunde sieht sie nicht.</small></p>"
		)
		for email in frappe.get_all("User", {"name": ["in", users], "enabled": 1}, pluck="email"):
			send_mail(email, f"{frappe.utils.strip_html(subject)} (#{issue})", body, issue)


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


def is_staff(email: str | None) -> bool:
	return (
		bool(email)
		and (
			frappe.db.get_value("User", {"email": email}, "user_type")
			or frappe.db.get_value("User", email, "user_type")
		)
		== "System User"
	)


def customer_email(issue) -> str | None:
	"""Adresse des Kunden zum Ticket.

	Legt ein Techniker das Ticket an, trägt ERPNext ihn selbst als Melder ein. Er ist dann nicht der Kunde.
	"""
	if issue.raised_by and "@" in issue.raised_by and not is_staff(issue.raised_by):
		return issue.raised_by
	if issue.contact:
		email = frappe.db.get_value("Contact", issue.contact, "email_id")
		if email:
			return email
	users = portal_users(issue.customer)
	return users[0] if len(users) == 1 else None


def portal_users(customer: str | None) -> list[str]:
	if not customer:
		return []
	return frappe.get_all("Portal User", {"parent": customer, "parenttype": "Customer"}, pluck="user")


def mailbox():
	"""Support-Postfach aus den Einstellungen, sofern es senden darf."""
	name = settings().email_account
	if not name:
		return None
	return frappe.db.get_value(
		"Email Account", {"name": name, "enable_outgoing": 1}, ["name", "email_id"], as_dict=True
	)


def send_mail(
	recipient: str,
	subject: str,
	message: str,
	issue: str | None,
	communication=None,
	attachments=None,
	auto=True,
) -> str | None:
	"""Verschickt eine Mail zum Ticket. Liefert bei Misserfolg den Grund, wirft aber nie.

	Der Bezug auf das Ticket in der Email Queue ordnet Antworten später über In-Reply-To wieder zu.
	"""
	kwargs = {}
	account = mailbox()
	if account:
		kwargs = {"sender": formataddr((account.name, account.email_id)), "reply_to": account.email_id}
	if auto:
		# Abwesenheitsassistenten sollen auf automatische Mails nicht antworten. Ältere v15 kennen das nicht.
		known = inspect.signature(frappe.sendmail).parameters
		if "auto_submitted" in known:
			kwargs["auto_submitted"] = "auto-generated"
		if "email_headers" in known:
			kwargs["email_headers"] = {"X-Auto-Response-Suppress": "All"}

	frappe.db.savepoint("sd_mail")
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		frappe.sendmail(
			recipients=[recipient],
			subject=subject,
			message=message,
			reference_doctype="Issue" if issue else None,
			reference_name=issue,
			communication=communication,
			attachments=attachments or [],
			**kwargs,
		)
	except Exception as e:
		frappe.db.rollback(save_point="sd_mail")
		frappe.log_error(title="Servicedesk: E-Mail fehlgeschlagen")
		return frappe.utils.strip_html(str(e)) or type(e).__name__
	finally:
		frappe.flags.mute_messages = muted
	return None


def portal_link(issue) -> str:
	return frappe.utils.get_url(f"/servicedesk/ticket?name={frappe.utils.quoted(issue.name)}")


def mail_customer(
	issue, message: str, communication: str | None = None, attachments=None, auto=True
) -> str | None:
	"""Mail an den Kunden. Liefert bei Misserfolg den Grund, damit die Antwort selbst nie verloren geht."""
	if issue.sd_internal:
		return _("Das Ticket ist intern, der Kunde bekommt keine E-Mail.")
	recipient = customer_email(issue)
	if not recipient:
		return _("Am Ticket ist keine E-Mail-Adresse des Kunden hinterlegt.")
	link = ""
	if frappe.db.get_value("User", recipient, "user_type") == "Website User":
		link = f'<p><a href="{portal_link(issue)}">Ticket {escape_html(issue.name)} im Kundenportal öffnen</a></p>'
	marker = f'<p style="color:#8a979b;font-size:12px">{REPLY_MARKER}</p>' if mailbox() else ""
	# "(#Name)" ordnet die Antwort auch dann zu, wenn das Mailprogramm den Bezug verliert
	return send_mail(
		recipient,
		f"{issue.subject} (#{issue.name})",
		marker + message + link,
		issue.name,
		communication,
		attachments,
		auto,
	)
