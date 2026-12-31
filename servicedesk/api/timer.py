import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime, time_diff_in_seconds

from servicedesk.events.issue import CLOSED, WORKING
from servicedesk.utils import settings


def get_running(user: str | None = None):
	name = frappe.db.get_value(
		"Ticket Time Entry", {"user": user or frappe.session.user, "to_time": ["is", "not set"]}
	)
	return frappe.get_doc("Ticket Time Entry", name) if name else None


def describe(entry) -> dict:
	return {
		"name": entry.name,
		"issue": entry.issue,
		"subject": entry.subject,
		"customer": entry.customer,
		# Sekunden vom Server, damit Zeitzone und Uhr des Browsers keine Rolle spielen
		"elapsed": max(0, int(time_diff_in_seconds(now_datetime(), entry.from_time))),
	}


@frappe.whitelist()
def active() -> dict | None:
	if frappe.session.user == "Guest" or not frappe.has_permission("Ticket Time Entry", "read"):
		return None
	entry = get_running()
	return describe(entry) if entry else None


@frappe.whitelist(methods=["POST"])
def start(issue: str) -> dict:
	"""Startet die Uhr. Läuft sie bereits auf einem anderen Ticket, wird dort sauber gestoppt."""
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	user = frappe.session.user
	if doc.sd_status == CLOSED:
		frappe.throw(_("Das Ticket ist geschlossen. Bitte zuerst wieder öffnen."))

	# Sperre gegen Doppelklick und zwei offene Browserfenster
	frappe.db.get_value("User", user, "name", for_update=True)
	running = get_running(user)
	if running and running.issue == issue:
		return describe(running)
	if running:
		finish(running)

	changed = False
	if not doc.sd_responsible and settings().take_on_start:
		doc.sd_responsible, changed = user, True
	if doc.sd_status != WORKING:
		doc.sd_status, changed = WORKING, True
	if changed:
		doc.save()

	entry = frappe.new_doc("Ticket Time Entry")
	entry.update(
		{
			"issue": issue,
			"subject": doc.subject,
			"user": user,
			"from_time": begin(user),
			"activity_type": settings().default_activity_type,
			"is_billable": settings().billable_by_default,
		}
	)
	entry.insert()
	return describe(entry)


def begin(user: str):
	"""Jetzt, aber nie vor dem Ende der letzten Zeit. ERPNext lehnt sonst beide Zeilen als Überschneidung ab."""
	last = frappe.db.get_value(
		"Ticket Time Entry", {"user": user, "to_time": ["is", "set"]}, "to_time", order_by="to_time desc"
	)
	now = now_datetime()
	return max(now, get_datetime(last)) if last else now


def finish(entry):
	end = now_datetime().replace(microsecond=0)
	if end <= get_datetime(entry.from_time):
		end = add_to_date(get_datetime(entry.from_time), seconds=1)
	entry.to_time = end
	if frappe.session.user != entry.user:
		entry.flags.ignore_permissions = True
	entry.save()
	return entry


@frappe.whitelist(methods=["POST"])
def stop() -> dict:
	frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
	entry = get_running()
	if not entry:
		frappe.throw(_("Es läuft gerade keine Uhr."))
	return finish(entry).as_dict()


@frappe.whitelist(methods=["POST"])
def discard() -> None:
	entry = get_running()
	if entry:
		entry.delete()


@frappe.whitelist()
def entries(issue: str) -> list[dict]:
	frappe.get_doc("Issue", issue).check_permission("read")
	rows = frappe.get_all(
		"Ticket Time Entry",
		filters={"issue": issue},
		fields=[
			"name",
			"user",
			"from_time",
			"to_time",
			"hours",
			"billing_hours",
			"contract_hours",
			"is_billable",
			"activity_type",
			"description",
			"timesheet",
			"sync_error",
		],
		order_by="from_time desc",
	)
	booked = set(
		frappe.get_all(
			"Timesheet",
			{"name": ["in", [r.timesheet for r in rows if r.timesheet] or [""]], "docstatus": 1},
			pluck="name",
		)
	)
	for row in rows:
		row.user_name = frappe.utils.get_fullname(row.user)
		row.booked = row.timesheet in booked
		if not row.to_time:
			row.elapsed = max(0, int(time_diff_in_seconds(now_datetime(), row.from_time)))
	return rows


@frappe.whitelist(methods=["POST"])
def save_entry(
	issue: str,
	name: str | None = None,
	from_time: str | None = None,
	to_time: str | None = None,
	description: str | None = None,
	activity_type: str | None = None,
	is_billable: int | str = 1,
) -> dict:
	"""Eintrag nachtragen oder korrigieren."""
	frappe.get_doc("Issue", issue).check_permission("write")
	if name:
		entry = frappe.get_doc("Ticket Time Entry", name)
		entry.check_permission("write")
	else:
		if not (from_time and to_time):
			frappe.throw(_("Bitte Beginn und Ende angeben."))
		entry = frappe.new_doc("Ticket Time Entry")
		entry.issue = issue
		entry.user = frappe.session.user
	if from_time:
		entry.from_time = from_time
	if to_time:
		entry.to_time = to_time
	entry.description = description
	entry.activity_type = activity_type
	entry.is_billable = cint(is_billable)
	entry.save()
	return entry.as_dict()


@frappe.whitelist(methods=["POST"])
def delete_entry(name: str) -> None:
	entry = frappe.get_doc("Ticket Time Entry", name)
	entry.check_permission("delete")
	entry.delete()


@frappe.whitelist(methods=["POST"])
def retry_timesheet(name: str) -> dict:
	entry = frappe.get_doc("Ticket Time Entry", name)
	entry.check_permission("write")
	entry.save()
	return entry.as_dict()


def warn_long_running():
	limit = cint(settings().warn_after_hours)
	if not limit:
		return
	from servicedesk.utils import notify

	for row in frappe.get_all(
		"Ticket Time Entry",
		{
			"to_time": ["is", "not set"],
			"warned": 0,
			"from_time": ["<", add_to_date(now_datetime(), hours=-limit)],
		},
		["name", "user", "issue"],
	):
		notify([row.user], f"Deine Uhr auf Ticket {row.issue} läuft seit über {limit} Stunden", row.issue)
		frappe.db.set_value("Ticket Time Entry", row.name, "warned", 1, update_modified=False)
