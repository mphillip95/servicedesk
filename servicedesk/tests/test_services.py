from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_days, add_to_date, flt, get_datetime, getdate, now_datetime, nowdate

from servicedesk import appointments, billing, checklists, expiry, followup, merge, reports
from servicedesk.api import overview, portal, tickets
from servicedesk.integrations import m365
from servicedesk.tests import test_extensions as ext
from servicedesk.tests.setup import make_item
from servicedesk.tests.test_servicedesk import ANNA, BERT, FREMD, TECH, ServicedeskTestCase

configure = ext.configure


class MailCase(ext.TestMail):
	"""Postfach und Hilfsfunktionen aus TestMail, ohne dessen Tests noch einmal laufen zu lassen."""


for name in [n for n in dir(ext.TestMail) if n.startswith("test_")]:
	setattr(MailCase, name, None)


class TestFollowup(MailCase):
	def waiting(self, days, **values):
		name = self.ticket()
		frappe.set_user(TECH)
		tickets.set_status(name, "Wartet auf Kunde")
		frappe.set_user("Administrator")
		since = add_to_date(now_datetime(), days=-days)
		frappe.db.set_value("Issue", name, {"sd_waiting_since": since, **values})
		return name

	def test_remind_then_close(self):
		name, fresh = self.waiting(4), self.waiting(1)
		before = len(self.queue(name, ANNA))
		followup.run()
		followup.run()
		self.assertEqual(len(self.queue(name, ANNA)), before + 1, "Nur eine Erinnerung")
		self.assertIsNone(frappe.db.get_value("Issue", fresh, "sd_reminded_on"))
		self.assertEqual(self.status(name)[0], "Wartet auf Kunde")
		frappe.db.set_value("Issue", name, "sd_reminded_on", add_to_date(now_datetime(), days=-8))
		followup.run()
		self.assertEqual(self.status(name), ("Geschlossen", "Closed"))
		frappe.set_user(ANNA)
		portal.reply(name, "Doch noch etwas")
		doc = frappe.get_doc("Issue", name)
		self.assertEqual((doc.sd_status, doc.sd_waiting_since, doc.sd_reminded_on), ("Neu", None, None))

	def test_long_wait_gets_reminder_first(self):
		name = self.waiting(60)
		followup.run()
		self.assertEqual(self.status(name)[0], "Wartet auf Kunde")
		self.assertTrue(frappe.db.get_value("Issue", name, "sd_reminded_on"))

	def test_failed_reminder_never_closes(self):
		name = self.waiting(60)
		with patch("servicedesk.followup.mail_customer", return_value="kaputt"):
			followup.run()
		self.assertIsNone(frappe.db.get_value("Issue", name, "sd_reminded_on"))
		self.assertEqual(self.status(name)[0], "Wartet auf Kunde")

	def test_approval_and_internal_stay_open(self):
		old = add_to_date(now_datetime(), days=-30)
		approval = self.waiting(40, sd_reminded_on=old, sd_approval="Ausstehend")
		internal = self.waiting(40, sd_reminded_on=old, sd_internal=1)
		configure(remind_days=3, close_days=10)
		followup.run()
		for name in (approval, internal):
			self.assertEqual(self.status(name)[0], "Wartet auf Kunde")

	def test_settings_are_checked(self):
		self.assertRaises(frappe.ValidationError, configure, remind_days=5, close_days=5)


class TestMerge(MailCase):
	def test_everything_moves(self):
		source, target = self.ticket(description="Erste Meldung"), self.ticket(description="Zweite Meldung")
		frappe.set_user(ANNA)
		portal.reply(source, "Nachtrag zur ersten")
		self.worked(source, 30)
		sent = self.queue(source, ANNA)[-1]
		frappe.set_user(TECH)
		merge.merge(source, target)
		self.assertEqual(self.status(source)[0], "Geschlossen")
		self.assertEqual(
			self.status(target)[0], "Neu", "Das Zusammenführen ändert den Status des Ziels nicht"
		)
		self.assertAlmostEqual(frappe.db.get_value("Issue", target, "sd_total_hours"), 0.5, 2)
		self.assertEqual(frappe.db.get_value("Timesheet Detail", {"sd_issue": target}, "sd_issue"), target)
		frappe.set_user(ANNA)
		thread = str(portal.get_thread(portal.get_ticket(target)))
		for text in ("Erste Meldung", "Zweite Meldung", "Nachtrag zur ersten"):
			self.assertEqual(thread.count(text), 1, text)
		self.assertRaises(frappe.ValidationError, portal.reply, source, "noch was")

		comm = self.receive(ANNA, "Re: egal", "<p>Per Mail</p>", reply_to=sent.message_id)
		self.assertEqual(comm.reference_name, target)
		comm = self.receive(ANNA, f"AW: Drucker (#{source})", "<p>Ohne Bezug</p>")
		self.assertEqual(comm.reference_name, target)
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, tickets.set_status, source, "Neu")

	def test_only_same_customer(self):
		frappe.set_user(TECH)
		mine, foreign = self.ticket(), self.ticket(FREMD)
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, merge.merge, mine, foreign)
		self.assertRaises(frappe.ValidationError, merge.merge, mine, mine)
		hidden = self.ticket()
		frappe.db.set_value("Issue", hidden, "sd_internal", 1)
		self.assertRaises(frappe.ValidationError, merge.merge, hidden, mine)


class TestChecklists(ServicedeskTestCase):
	def test_add_tick_and_template(self):
		name = self.ticket()
		frappe.set_user(TECH)
		checklists.add(name, "Serverwartung")
		checklists.add(name, "Serverwartung", "Extra")
		rows = frappe.get_doc("Issue", name).sd_checklist
		self.assertEqual(len(rows), len(checklists.TEMPLATES["Serverwartung"]) + 1)
		checklists.tick(name, rows[0].name, 1)
		row = frappe.get_doc("Issue", name).sd_checklist[0]
		self.assertEqual((row.done, row.done_by), (1, TECH))
		other = self.ticket()
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, checklists.tick, other, rows[0].name, 1)

	def test_issue_type_brings_its_list(self):
		frappe.db.set_value("Issue Type", "Service Request", "sd_checklist_template", "PC-Tausch")
		frappe.clear_document_cache("Issue Type", "Service Request")
		name = self.ticket(issue_type="Service Request")
		self.assertEqual(len(frappe.get_doc("Issue", name).sd_checklist), 5)
		frappe.clear_document_cache("Issue Type", "Service Request")


class TestExpiry(ServicedeskTestCase):
	def entry(self, days, **values):
		doc = frappe.new_doc("Servicedesk Expiry")
		doc.update(
			{
				"title": "example.com",
				"kind": "Domain",
				"customer": self.customer,
				"expires_on": add_days(nowdate(), days),
				**values,
			}
		)
		return doc.insert()

	def count(self, **filters):
		return frappe.db.count("Issue", {"sd_source": expiry.SOURCE, **filters})

	def test_one_ticket_per_date(self):
		doc, before = self.entry(20), self.count()
		self.entry(200)
		self.entry(0)
		expiry.run()
		expiry.run()
		self.assertEqual(self.count() - before, 2)
		issue = frappe.get_doc("Issue", doc.reload().last_issue)
		self.assertEqual((issue.customer, issue.sd_internal), (self.customer, 1))
		doc.expires_on = add_days(nowdate(), 25)
		doc.save()
		expiry.run()
		self.assertEqual(self.count() - before, 3)

	def test_contract_end(self):
		contract = ext.TestContracts.contract(self, end_date=add_days(nowdate(), 10))
		before = self.count()
		expiry.run()
		expiry.run()
		self.assertEqual(self.count() - before, 1)
		self.assertEqual(getdate(contract.reload().noticed_for), getdate(contract.end_date))

	def test_certificate(self):
		date = getdate(add_days(nowdate(), 90))
		with patch("servicedesk.expiry.read_certificate", return_value=date):
			doc = self.entry(0, kind="Zertifikat", host="www.example.com", expires_on=None)
		self.assertEqual(getdate(doc.expires_on), date)
		with patch("servicedesk.expiry.read_certificate", side_effect=OSError("zu")):
			expiry.refresh_certificate(doc.name)
		doc.reload()
		self.assertIn("nicht erreichbar", doc.check_error)
		self.assertEqual(getdate(doc.expires_on), date, "Ein Ausfall löscht das bekannte Datum nicht")
		self.assertEqual(expiry.split_host("https://mail.example.com:993/x"), ("mail.example.com", 993))


class TestReports(MailCase):
	def test_monthly_report(self):
		frappe.db.set_value("Customer", self.customer, {"sd_report_monthly": 1, "sd_report_email": ANNA})
		frappe.db.set_value("Customer", self.other, {"sd_report_monthly": 1, "sd_report_email": FREMD})
		name = self.ticket()
		hidden = self.ticket(subject="Geheim")
		frappe.db.set_value("Issue", hidden, "sd_internal", 1)
		for issue in (name, hidden):
			frappe.db.set_value("Issue", issue, "opening_date", "2026-03-15")
		with patch("servicedesk.reports.nowdate", return_value="2026-04-01"):
			reports.run()
			reports.run()
		found = frappe.get_all("Servicedesk Customer Report", {"auto": 1}, pluck="name")
		self.assertEqual(len(found), 1, "Ohne Tickets kein Bericht, und keiner doppelt")
		doc = frappe.get_doc("Servicedesk Customer Report", found[0])
		self.assertEqual((str(doc.from_date), str(doc.to_date)), ("2026-03-01", "2026-03-31"))
		self.assertIsNone(doc.sent_on)
		self.assertNotIn("Geheim", doc.get_preview())
		pdf = {"fname": "Bericht.pdf", "fcontent": b"%PDF-1.4"}
		with patch("frappe.attach_print", return_value=pdf):
			doc.send_to_customer()
		self.assertTrue(doc.reload().sent_on)
		mail = frappe.get_last_doc("Email Queue")
		self.assertIn("Bericht.pdf", mail.message)
		self.assertEqual([r.recipient for r in mail.recipients], [ANNA])


class TestBilling(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		self.item = make_item("SD Arbeitszeit")
		self.part = make_item("SD Netzteil")
		configure(billing_item=self.item)

	def test_draft_with_time_fee_and_material(self):
		contract = ext.TestContracts.contract(
			self, included_hours=0.5, fee=99, fee_item=self.item, fee_from=add_days(nowdate(), -60)
		)
		name = self.ticket()
		self.worked(name, 90, ago=300)
		visit = frappe.new_doc("Servicedesk Appointment")
		visit.update(
			{
				"issue": name,
				"technician": TECH,
				"status": "Erledigt",
				"starts_on": add_to_date(now_datetime(), hours=-3),
				"ends_on": add_to_date(now_datetime(), hours=-2),
				"materials": [{"item_code": self.part, "qty": 2, "rate": 35}],
			}
		)
		visit.insert()
		end = add_days(nowdate(), 31)
		preview = billing.preview(self.customer, end)
		self.assertAlmostEqual(preview["hours"], 1.0, 2)
		self.assertEqual((len(preview["drafts"]), len(preview["fees"]), preview["materials"]), (1, 1, 1))

		invoice = frappe.get_doc("Sales Invoice", billing.create_invoice(self.customer, end))
		self.assertEqual(invoice.docstatus, 0)
		amounts = sorted(round(flt(i.amount)) for i in invoice.get("items"))
		self.assertEqual(amounts, [70, 99, 100])
		self.assertEqual(len(invoice.timesheets), 1)
		self.assertIn(name, str([i.description for i in invoice.get("items")]))

		self.assertRaises(frappe.ValidationError, billing.create_invoice, self.customer, end)
		invoice.delete()
		again = billing.preview(self.customer, end)
		self.assertAlmostEqual(again["hours"], 1.0, 2)
		self.assertEqual((len(again["fees"]), again["materials"]), (1, 1), "Nach dem Löschen wieder offen")
		self.assertEqual(contract.fee, 99)

	def test_monthly_fee_periods(self):
		ext.TestContracts.contract(
			self, period="Monat", start_date="2026-01-15", fee=50, fee_item=self.item, fee_from="2026-02-01"
		)
		starts = [str(f.start) for f in billing.get_fees(self.customer, "2026-04-01")]
		self.assertEqual(starts, ["2026-02-01", "2026-03-01", "2026-04-01"])

	def test_technician_may_not_bill(self):
		frappe.set_user(TECH)
		self.assertRaises(frappe.PermissionError, billing.create_invoice, self.customer, nowdate())


class Graph:
	"""Nachgebautes Microsoft Graph."""

	def __init__(self):
		self.busy, self.events, self.calls, self.down = [], {}, [], False

	def __call__(self, method, url, **kwargs):
		self.calls.append((method, url, kwargs))
		if "login.microsoftonline.com" in url:
			return self.answer(200, {"access_token": "t", "expires_in": 3600})
		if self.down:
			return self.answer(503, {"error": {"message": "weg"}})
		if "/calendarView" in url:
			return self.answer(200, {"value": self.busy})
		key = url.rpartition("/")[2]
		if method == "POST":
			key = f"ev{len(self.events) + 1}"
			self.events[key] = kwargs["json"]
			return self.answer(201, {"id": key})
		if key not in self.events:
			return self.answer(404, {})
		if method == "DELETE":
			del self.events[key]
			return self.answer(204, None)
		if method == "PATCH":
			self.events[key].update(kwargs["json"])
		return self.answer(200, {"id": key, **self.events[key]})

	def answer(self, status, body):
		response = MagicMock(status_code=status, content=b"x" if body is not None else b"")
		response.json.return_value = body
		return response

	def block(self, start, end, show="busy"):
		stamp = lambda m: {"dateTime": m365.to_utc(m) + ".0000000", "timeZone": "UTC"}  # noqa: E731
		self.busy.append({"id": "fremd", "start": stamp(start), "end": stamp(end), "showAs": show})


class TestAppointments(MailCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Servicedesk Appointment")
		hours = [
			{"weekday": day, "from_time": "09:00:00", "to_time": "12:00:00"}
			for day in ("Montag", "Dienstag", "Mittwoch")
		]
		conf = frappe.get_doc("Servicedesk Settings")
		conf.set("booking_hours", hours)
		conf.update(
			{
				**{"m365_enabled": 1, "m365_user": TECH, "m365_mailbox": "tech@firma.example"},
				**{"m365_tenant": "tenant", "m365_client": "client", "m365_secret": "geheim"},
				**{"booking_enabled": 1, "booking_released_only": 0, "booking_duration": 60},
				**{"booking_buffer": 30, "booking_notice": 24, "booking_days": 21, "booking_max": 2},
				"booking_holidays": None,
			}
		)
		conf.save()
		self.graph = Graph()
		patcher = patch("servicedesk.integrations.m365.requests.request", side_effect=self.graph)
		patcher.start()
		self.addCleanup(patcher.stop)
		m365.forget_token()
		self.monday = datetime.combine(getdate(nowdate()), datetime.min.time())
		self.monday += timedelta(days=(7 - self.monday.weekday()) + 7)

	def at(self, hour, minute=0, day=0):
		return self.monday + timedelta(days=day, hours=hour, minutes=minute)

	def book(self, ticket, start, user=ANNA):
		frappe.set_user(user)
		name = portal.book_appointment(ticket, str(start), "Hauptstr. 1", note="Klingel <b>links</b>")
		frappe.set_user("Administrator")
		return frappe.get_doc("Servicedesk Appointment", name)

	def test_only_released_days_and_free_times(self):
		self.graph.block(self.at(9, 30), self.at(10))
		self.graph.block(self.at(9, day=1), self.at(12, day=1), "free")
		self.graph.block(self.at(0, day=2), self.at(24, day=2), "oof")
		slots = appointments.get_slots()
		self.assertEqual({s.weekday() for s in slots}, {0, 1, 2})
		same_day = [s for s in slots if s.date() == self.monday.date()]
		self.assertEqual(same_day, [self.at(10, 30), self.at(11)])
		self.assertEqual(len([s for s in slots if s.date() == self.at(0, day=1).date()]), 5)
		self.assertFalse([s for s in slots if s.date() == self.at(0, day=2).date()])
		self.assertGreaterEqual(min(slots), now_datetime() + timedelta(hours=24))
		query = next(k["params"] for _m, url, k in self.graph.calls if "calendarView" in url)
		self.assertNotIn("subject", query["$select"], "Betreffs fremder Termine werden nicht gelesen")

	def test_booking_creates_event_and_mail(self):
		ticket = self.ticket()
		tickets.set_status(ticket, "Wartet auf Kunde")
		doc = self.book(ticket, self.at(9))
		self.assertEqual((doc.customer, doc.technician, doc.travel_minutes), (self.customer, TECH, 60))
		event = self.graph.events[doc.event_id]
		self.assertEqual(event["start"]["dateTime"], m365.to_utc(self.at(9)))
		self.assertIn("Hauptstr. 1", event["location"]["displayName"])
		self.assertEqual(self.status(ticket)[0], "Neu")
		mail = self.queue(ticket, ANNA)[-1]
		self.assertIn("termin.ics", mail.message)
		second = self.ticket()
		for taken in (self.at(9), self.at(10), self.at(8), self.at(9, day=4), self.at(9, 10, day=1)):
			with self.subTest(taken=taken):
				self.assertRaises(frappe.ValidationError, self.book, second, taken)
		self.assertRaises(frappe.ValidationError, self.book, ticket, self.at(11))
		self.assertRaises(frappe.PermissionError, self.book, second, self.at(11), FREMD)
		self.book(second, self.at(11))
		third = self.ticket()
		self.assertFalse(
			[s for s in appointments.get_slots() if s.date() == self.monday.date()], "Höchstens 2 am Tag"
		)
		self.assertRaises(frappe.ValidationError, self.book, third, self.at(9))

	def test_calendar_down_means_no_booking(self):
		ticket = self.ticket()
		self.graph.down = True
		frappe.set_user(ANNA)
		self.assertTrue(portal.get_slots(portal.get_ticket(ticket))["error"])
		self.assertRaises(frappe.ValidationError, self.book, ticket, self.at(9))
		self.assertEqual(frappe.db.count("Servicedesk Appointment", {"issue": ticket}), 0)

	def test_customer_cancels_in_time_only(self):
		ticket = self.ticket()
		doc = self.book(ticket, self.at(9))
		frappe.set_user(BERT)
		portal.cancel_appointment(ticket)
		self.assertEqual(self.graph.events, {})
		self.assertEqual(doc.reload().status, "Abgesagt")
		doc = self.book(ticket, self.at(9))
		soon = now_datetime() + timedelta(hours=3)
		frappe.db.set_value(doc.doctype, doc.name, {"starts_on": soon, "ends_on": soon + timedelta(hours=1)})
		frappe.set_user(ANNA)
		self.assertRaises(frappe.ValidationError, portal.cancel_appointment, ticket)

	def test_changes_in_outlook_come_back(self):
		ticket = self.ticket()
		doc = self.book(ticket, self.at(9))
		mails = len(self.queue(ticket, ANNA))
		event = self.graph.events[doc.event_id]
		event["start"] = {"dateTime": m365.to_utc(self.at(14)) + ".0000000"}
		event["end"] = {"dateTime": m365.to_utc(self.at(15)) + ".0000000"}
		appointments.pull()
		appointments.pull()
		self.assertEqual(get_datetime(doc.reload().starts_on), self.at(14))
		self.assertEqual(len(self.queue(ticket, ANNA)), mails + 1, "Eine Mail zum neuen Termin")
		self.graph.events.clear()
		appointments.pull()
		appointments.pull()
		doc.reload()
		self.assertEqual((doc.status, doc.sync_error), ("Bestätigt", appointments.GONE))
		self.assertEqual(self.graph.events, {}, "Gelöschtes wird nicht von selbst neu angelegt")

	def test_staff_appointment_survives_outage(self):
		self.graph.down = True
		doc = frappe.new_doc("Servicedesk Appointment")
		doc.update(
			{"issue": self.ticket(), "technician": TECH, "starts_on": self.at(15), "ends_on": self.at(16)}
		)
		doc.insert()
		self.assertIn("503", doc.reload().sync_error)
		self.graph.down = False
		appointments.pull()
		self.assertTrue(doc.reload().event_id)
		self.assertIsNone(doc.sync_error)

	def test_finish_books_time_with_travel(self):
		doc = frappe.new_doc("Servicedesk Appointment")
		start = add_to_date(now_datetime(), hours=-4).replace(microsecond=0)
		doc.update(
			{
				"issue": self.ticket(),
				"technician": TECH,
				"starts_on": start,
				"ends_on": add_to_date(start, hours=1),
				"travel_minutes": 30,
			}
		)
		doc.insert()
		frappe.set_user(TECH)
		appointments.finish(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Erledigt")
		self.assertAlmostEqual(frappe.db.get_value("Ticket Time Entry", doc.time_entry, "hours"), 1.5, 2)
		self.assertRaises(frappe.ValidationError, appointments.finish, doc.name)

	def test_released_tickets_only_and_needs_calendar(self):
		configure(booking_released_only=1)
		name = self.ticket()
		self.assertFalse(appointments.booking_open(frappe.get_doc("Issue", name)))
		frappe.db.set_value("Issue", name, "sd_booking", 1)
		self.assertTrue(appointments.booking_open(frappe.get_doc("Issue", name)))
		self.assertRaises(frappe.ValidationError, configure, m365_enabled=0)

	def test_page(self):
		from frappe.utils import set_request
		from frappe.website.serve import get_response

		name = self.ticket()
		frappe.set_user(ANNA)
		frappe.local.form_dict = frappe._dict(name=name)
		set_request(method="GET", path="servicedesk/termin")
		response = get_response("servicedesk/termin")
		html = response.get_data(as_text=True)
		self.assertEqual(response.status_code, 200, html[-1500:])
		self.assertIn("Montag, ", html)
		self.assertNotIn("Donnerstag, ", html)


class TestOverview(ServicedeskTestCase):
	def test_numbers(self):
		name = self.ticket(issue_type="Incident")
		self.worked(name, 30)
		frappe.set_user(TECH)
		data = overview.load()
		cards = {c["label"]: c["count"] for c in data["cards"]}
		overdue = cards["Überfällig"]
		self.assertLess(overdue, cards["Offen"], "Tickets ohne Frist sind nicht überfällig")
		frappe.db.set_value("Issue", name, "sla_resolution_by", add_to_date(now_datetime(), hours=-1))
		again = {c["label"]: c["count"] for c in overview.load()["cards"]}
		self.assertEqual(again["Überfällig"], overdue + 1)
		self.assertGreaterEqual(cards["Ohne Verantwortlichen"], 1)
		self.assertAlmostEqual(data["weeks"][-1]["hours"] + data["weeks"][-2]["hours"], 0.5, 2)
		self.assertIn(self.customer, [c["customer"] for c in data["customers"]])
		frappe.set_user(ANNA)
		self.assertRaises(frappe.PermissionError, overview.load)
