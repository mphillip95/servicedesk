"""Vor-Ort-Einsätze: freie Zeiten berechnen, buchen und mit dem Kalender abgleichen."""

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import (
	add_to_date,
	cint,
	escape_html,
	format_datetime,
	get_datetime,
	get_time,
	getdate,
	now_datetime,
)

from servicedesk.integrations import m365
from servicedesk.utils import mail_customer, notify, settings, support_users

PLANNED, DONE, CANCELLED = "Bestätigt", "Erledigt", "Abgesagt"
DOCTYPE = "Servicedesk Appointment"
WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
STEP = timedelta(minutes=30)


def label(moment) -> str:
	return format_datetime(moment, "dd.MM.yyyy 'um' HH:mm") + " Uhr"


# --- Freie Zeiten ---


def booking_open(issue) -> bool:
	conf = settings()
	return bool(
		conf.m365_enabled
		and conf.booking_enabled
		and issue.sd_status != "Geschlossen"
		and not issue.sd_internal
		and (issue.sd_booking or not conf.booking_released_only)
	)


def get_planned(start, end, exclude: str | None = None) -> list[dict]:
	return frappe.get_all(
		DOCTYPE,
		{
			"technician": settings().m365_user,
			"status": PLANNED,
			"starts_on": ["<", end],
			"ends_on": [">", start],
			"name": ["!=", exclude or ""],
		},
		["name", "starts_on", "ends_on"],
		limit_page_length=0,
	)


def get_slots(day_from=None, day_to=None) -> list[datetime]:
	"""Beginnzeiten, die laut Regeln, Kalender und eigenen Einsätzen frei sind.

	Ist der Kalender nicht erreichbar, wirft get_busy einen Fehler. Dann wird nichts angeboten, statt zu raten.
	"""
	conf, now = settings(), now_datetime()
	earliest = now + timedelta(hours=cint(conf.booking_notice))
	first = max(earliest.date(), getdate(day_from) if day_from else earliest.date())
	last = getdate(now + timedelta(days=cint(conf.booking_days) or 28))
	if day_to:
		last = min(last, getdate(day_to))
	if first > last:
		return []

	duration = timedelta(minutes=cint(conf.booking_duration) or 60)
	buffer = timedelta(minutes=cint(conf.booking_buffer))
	begin, finish = datetime.combine(first, time.min), datetime.combine(last + timedelta(days=1), time.min)
	planned = get_planned(begin, finish)
	busy = [(b[0], b[1]) for b in m365.get_busy(begin - buffer, finish + buffer)]
	busy += [(get_datetime(p.starts_on), get_datetime(p.ends_on)) for p in planned]
	holidays = get_holidays(first, last)

	slots, day = [], first
	while day <= last:
		full = cint(conf.booking_max) and sum(getdate(p.starts_on) == day for p in planned) >= cint(
			conf.booking_max
		)
		if day not in holidays and not full:
			for window in conf.booking_hours:
				if window.weekday != WEEKDAYS[day.weekday()]:
					continue
				slot = datetime.combine(day, get_time(window.from_time))
				closing = datetime.combine(day, get_time(window.to_time))
				while slot + duration <= closing:
					if slot >= earliest and not any(
						slot - buffer < e and slot + duration + buffer > s for s, e in busy
					):
						slots.append(slot)
					slot += STEP
		day += timedelta(days=1)
	return sorted(set(slots))


def get_holidays(first, last) -> set:
	name = settings().booking_holidays
	if not name:
		return set()
	rows = frappe.get_all(
		"Holiday", {"parent": name, "holiday_date": ["between", [first, last]]}, pluck="holiday_date"
	)
	return {getdate(d) for d in rows}


# --- Buchung durch den Kunden ---


def current(issue: str):
	name = frappe.db.get_value(
		DOCTYPE,
		{"issue": issue, "status": PLANNED, "ends_on": [">=", now_datetime()]},
		order_by="starts_on asc",
	)
	return frappe.get_doc(DOCTYPE, name) if name else None


def can_cancel(doc) -> bool:
	return get_datetime(doc.starts_on) >= now_datetime() + timedelta(hours=cint(settings().booking_notice))


def book(issue, start: str, address: str, phone: str = "", note: str = ""):
	if not booking_open(issue):
		frappe.throw(_("Für dieses Ticket ist keine Terminbuchung möglich."))
	if not address.strip():
		frappe.throw(_("Bitte geben Sie die Adresse an."))
	conf = settings()
	# Zwei Kunden, die gleichzeitig buchen, laufen hier nacheinander
	frappe.db.get_value("User", conf.m365_user, "name", for_update=True)
	if current(issue.name):
		frappe.throw(_("Für dieses Ticket gibt es schon einen Termin."))
	moment = get_datetime(start)
	try:
		free = moment in get_slots(moment.date(), moment.date())
	except m365.CalendarError:
		frappe.log_error(title="Servicedesk: Kalender nicht erreichbar")
		frappe.throw(_("Termine lassen sich gerade nicht buchen. Bitte versuchen Sie es später noch einmal."))
	if not free:
		frappe.throw(_("Diese Zeit ist inzwischen vergeben. Bitte wählen Sie eine andere."))

	doc = frappe.new_doc(DOCTYPE)
	doc.update(
		{
			"issue": issue.name,
			"customer": issue.customer,
			"technician": conf.m365_user,
			"starts_on": moment,
			"ends_on": moment + timedelta(minutes=cint(conf.booking_duration) or 60),
			"travel_minutes": cint(conf.booking_buffer) * 2,
			"address": address.strip()[:500],
			"phone": phone.strip()[:100],
			"note": note.strip()[:1000],
			"booked_by": frappe.session.user,
		}
	)
	# Ohne Eintrag im Kalender wäre die Zusage an den Kunden nichts wert
	doc.flags.sd_strict = True
	doc.insert(ignore_permissions=True)
	return doc


# --- Kalender und Benachrichtigung ---


def synced(doc) -> bool:
	conf = settings()
	return bool(conf.m365_enabled and doc.technician == conf.m365_user)


def push(doc, before=None):
	"""Überträgt den Einsatz in den Kalender. Scheitert das, bleibt der Einsatz und der Grund steht dabei."""
	if doc.flags.sd_from_calendar:
		return
	wanted = synced(doc) and doc.status != CANCELLED
	if not wanted and not doc.event_id:
		return
	watched = ("starts_on", "ends_on", "address", "phone", "note", "status", "technician", "issue")
	if (
		doc.event_id
		and wanted
		and before
		and not doc.sync_error
		and not any(doc.has_value_changed(f) for f in watched)
	):
		return
	values = {"sync_error": None}
	try:
		if wanted and doc.event_id:
			m365.update_event(doc)
		elif wanted:
			values["event_id"] = m365.create_event(doc)
		else:
			m365.delete_event(doc.event_id)
			values["event_id"] = None
	except frappe.DoesNotExistError:
		values["event_id"] = m365.create_event(doc)
	except m365.CalendarError as e:
		if doc.flags.sd_strict:
			frappe.log_error(title="Servicedesk: Termin nicht im Kalender")
			frappe.throw(
				_("Termine lassen sich gerade nicht buchen. Bitte versuchen Sie es später noch einmal.")
			)
		values["sync_error"] = str(e)
	doc.db_set(values, update_modified=False)


def announce(doc, before=None):
	"""Kunde und Techniker erfahren von neuen, verschobenen und abgesagten Einsätzen."""
	issue = frappe.get_doc("Issue", doc.issue)
	moved = before and get_datetime(before.starts_on) != get_datetime(doc.starts_on)
	if doc.status == CANCELLED:
		if not before or before.status == CANCELLED:
			return
		text, title = (
			f"Ihr Vor-Ort-Termin am <b>{label(before.starts_on)}</b> ist abgesagt.",
			"Termin abgesagt",
		)
	elif doc.status == PLANNED and (not before or before.status != PLANNED):
		text, title = f"Ihr Vor-Ort-Termin steht: <b>{label(doc.starts_on)}</b>.", "Neuer Termin"
	elif doc.status == PLANNED and moved:
		text, title = (
			f"Ihr Vor-Ort-Termin wurde auf <b>{label(doc.starts_on)}</b> verschoben.",
			"Termin verschoben",
		)
	else:
		return
	details = "".join(
		f"<p>{name}: {escape_html(value).replace(chr(10), '<br>')}</p>"
		for name, value in (("Adresse", doc.address), ("Hinweis", doc.note))
		if value
	)
	attachments = [{"fname": "termin.ics", "fcontent": calendar_file(doc)}] if doc.status == PLANNED else []
	mail_customer(issue, f"<p>{text}</p>{details}", attachments=attachments)
	issue.add_comment("Info", f"{title}: {label(doc.starts_on)}")
	notify(
		{doc.technician, issue.sd_responsible},
		f"{title} zu {issue.name}: {escape_html(issue.subject)}, {label(doc.starts_on)}",
		issue.name,
		details,
	)


def calendar_file(doc) -> str:
	def text(value):
		value = (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
		return value.replace("\r", "").replace("\n", "\\n")

	def stamp(moment):
		return m365.to_utc(moment).replace("-", "").replace(":", "") + "Z"

	return "\r\n".join(
		[
			"BEGIN:VCALENDAR",
			"VERSION:2.0",
			"PRODID:-//Servicedesk//DE",
			"BEGIN:VEVENT",
			f"UID:{doc.name}@{frappe.local.site}",
			f"DTSTAMP:{stamp(now_datetime())}",
			f"DTSTART:{stamp(doc.starts_on)}",
			f"DTEND:{stamp(doc.ends_on)}",
			f"SUMMARY:{text(f'Vor-Ort-Termin: {doc.subject or doc.issue}')}",
			f"LOCATION:{text(doc.address)}",
			"END:VEVENT",
			"END:VCALENDAR",
			"",
		]
	)


def scheduled_pull():
	if cint(frappe.db.get_single_value("Servicedesk Settings", "m365_enabled")):
		frappe.enqueue(
			"servicedesk.appointments.pull", queue="long", job_id="servicedesk_m365_pull", deduplicate=True
		)


def pull():
	"""Übernimmt Änderungen aus Outlook und holt gescheiterte Übertragungen nach."""
	for name in frappe.get_all(
		DOCTYPE,
		{"status": PLANNED, "technician": settings().m365_user, "ends_on": [">", now_datetime()]},
		pluck="name",
	):
		frappe.db.savepoint("sd_calendar")
		try:
			compare(frappe.get_doc(DOCTYPE, name))
		except m365.CalendarError:
			frappe.db.rollback(save_point="sd_calendar")
			frappe.log_error(title="Servicedesk: Kalenderabgleich fehlgeschlagen")
			return
		except Exception:
			frappe.db.rollback(save_point="sd_calendar")
			frappe.log_error(title=f"Servicedesk: Kalenderabgleich für {name} fehlgeschlagen")


GONE = "Der Termin wurde im Kalender gelöscht. Bitte hier absagen oder erneut speichern."


def compare(doc):
	if doc.sync_error == GONE:
		return
	if not doc.event_id or doc.sync_error:
		push(doc)
		return
	event = m365.get_event(doc.event_id)
	if not event:
		# Ein versehentlich gelöschter Eintrag soll dem Kunden nicht automatisch absagen
		doc.db_set({"event_id": None, "sync_error": GONE}, update_modified=False)
		issue = frappe.db.get_value("Issue", doc.issue, ["name", "sd_responsible"], as_dict=True)
		notify(
			{doc.technician, issue.sd_responsible}
			if issue.sd_responsible
			else {doc.technician, *support_users()},
			f"Termin am {label(doc.starts_on)} zu {issue.name} fehlt im Kalender, der Kunde rechnet noch damit",
			issue.name,
		)
		return
	start, end = m365.times(event)
	if (start, end) != (get_datetime(doc.starts_on), get_datetime(doc.ends_on)):
		doc.starts_on, doc.ends_on = start, end
		doc.flags.sd_from_calendar = True
		doc.flags.ignore_permissions = True
		doc.save()


@frappe.whitelist(methods=["POST"])
def finish(appointment: str) -> str | None:
	"""Einsatz erledigt: legt den Zeiteintrag samt Fahrtzeit an."""
	from servicedesk.api.timer import save_entry

	doc = frappe.get_doc(DOCTYPE, appointment)
	doc.check_permission("write")
	if doc.status == CANCELLED:
		frappe.throw(_("Der Einsatz wurde abgesagt."))
	if get_datetime(doc.ends_on) > now_datetime():
		frappe.throw(_("Der Einsatz ist noch nicht vorbei. Bitte bei Bedarf das Ende anpassen."))
	if doc.time_entry and frappe.db.exists("Ticket Time Entry", doc.time_entry):
		frappe.throw(_("Die Zeit ist bereits erfasst."))
	if doc.technician != frappe.session.user:
		frappe.throw(
			_("Die Zeit kann nur {0} selbst erfassen.").format(frappe.utils.get_fullname(doc.technician))
		)
	travel = cint(doc.travel_minutes) if settings().travel_note else 0
	entry = save_entry(
		issue=doc.issue,
		from_time=str(get_datetime(doc.starts_on)),
		# Hin- und Rückfahrt hängen als Dauer hinten an, so überschneidet sich nichts mit der Zeit davor
		to_time=str(
			min(add_to_date(get_datetime(doc.ends_on), minutes=travel), now_datetime().replace(microsecond=0))
		),
		description=_("Vor-Ort-Einsatz") + (f" inkl. {travel} Min. Fahrt" if travel else ""),
		activity_type=settings().default_activity_type,
		is_billable=settings().billable_by_default,
	)
	doc.status = DONE
	doc.time_entry = entry["name"]
	doc.save()
	return entry.get("sync_error")


@frappe.whitelist(methods=["GET"])
def test_calendar() -> dict:
	"""Liest probeweise freie Zeiten. Ändert nichts im Kalender."""
	frappe.only_for("System Manager")
	try:
		now = now_datetime()
		busy = m365.get_busy(now, now + timedelta(days=7))
		return {"ok": 1, "busy": len(busy), "slots": [label(s) for s in get_slots()[:5]]}
	except frappe.DoesNotExistError:
		return {"ok": 0, "error": "Microsoft 365 kennt dieses Postfach oder diesen Mandanten nicht."}
	except m365.CalendarError as e:
		return {"ok": 0, "error": str(e)}
