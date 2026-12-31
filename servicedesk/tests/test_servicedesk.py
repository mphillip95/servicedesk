from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, flt, get_datetime, now_datetime, nowdate, set_request

from servicedesk.api import portal, tickets, timer
from servicedesk.integrations import tactical_rmm
from servicedesk.servicedesk.doctype.ticket_time_entry.ticket_time_entry import round_up
from servicedesk.tests.setup import make_activity, make_customer, make_employee, make_user

TECH, TECH2 = "sd-tech@example.com", "sd-tech2@example.com"
ANNA, BERT, FREMD = "sd-anna@example.com", "sd-bert@example.com", "sd-fremd@example.com"


class ServicedeskTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for user in (TECH, TECH2):
			make_user(user, ["Support Team", "Employee"])
			make_employee(user)
		for user in (ANNA, BERT, FREMD):
			make_user(user, ["Customer"], "Website User")
		cls.customer = make_customer("SD Kunde Eins", ANNA)
		doc = frappe.get_doc("Customer", cls.customer)
		if BERT not in [p.user for p in doc.portal_users]:
			doc.append("portal_users", {"user": BERT})
			doc.save()
		cls.other = make_customer("SD Kunde Zwei", FREMD)
		make_activity()
		# tearDown nimmt nach jedem Test alles zurück, die Stammdaten sollen bleiben
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		# Die Testumgebung baut keine Stylesheets, E-Mails und Druckformate verlangen aber danach
		frappe.local.assets_json = frappe._dict()
		# Einzelne Tests speichern fest (Seitenaufrufe), deren Zeiten dürfen hier nicht mehr stören
		for doctype in ("Timesheet Detail", "Timesheet", "Ticket Time Entry"):
			frappe.db.delete(doctype)
		conf = frappe.get_doc("Servicedesk Settings")
		conf.update(
			{
				"create_timesheets": 1,
				"timesheet_period": "Monat",
				"default_activity_type": "Service",
				"billing_increment": 0,
				"billable_by_default": 1,
				"take_on_start": 1,
				"email_account": None,
				"mail_on_create": 0,
				"mail_on_status": 0,
				"mail_on_close": 0,
				"mail_staff": 0,
				"remind_days": 3,
				"close_days": 10,
				"m365_enabled": 0,
				"booking_enabled": 0,
				"report_send": "Erst nach Freigabe",
				"rmm_alerts": 0,
				"vuln_enabled": 0,
				"portal_devices": 1,
				"rmm_enabled": 0,
			}
		)
		conf.set("rmm_clients", [])
		conf.save()

	def tearDown(self):
		if hasattr(frappe.local, "request"):
			del frappe.local.request
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_document_cache("Servicedesk Settings", "Servicedesk Settings")

	def ticket(self, user=ANNA, **kwargs):
		frappe.set_user(user)
		name = portal.create_ticket(
			kwargs.pop("subject", "Drucker geht nicht"), kwargs.pop("description", "Papierstau"), **kwargs
		)
		frappe.set_user("Administrator")
		return name

	def status(self, name):
		return frappe.db.get_value("Issue", name, ["sd_status", "status"])

	def worked(self, issue, minutes=30, user=TECH, ago=120, **kwargs):
		frappe.set_user(user)
		start = add_to_date(now_datetime(), minutes=-ago)
		entry = timer.save_entry(
			issue=issue,
			from_time=str(start),
			to_time=str(add_to_date(start, minutes=minutes)),
			activity_type="Service",
			**kwargs,
		)
		frappe.set_user("Administrator")
		return frappe.get_doc("Ticket Time Entry", entry["name"])


class TestInstall(ServicedeskTestCase):
	def test_issue_types_exist(self):
		for name in ("Incident", "Major Incident", "Service Request", "Change Request", "Task", "Ticket"):
			self.assertTrue(frappe.db.exists("Issue Type", name), name)

	def test_status_options(self):
		field = frappe.get_meta("Issue").get_field("sd_status")
		self.assertEqual(
			field.options.split("\n"),
			["Neu", "Zugewiesen", "In Bearbeitung", "Wartet auf Kunde", "Geschlossen"],
		)
		self.assertTrue(frappe.get_meta("Issue").get_field("status").hidden)

	def test_default_settings(self):
		conf = frappe.get_meta("Servicedesk Settings")
		self.assertEqual(conf.get_field("mail_on_create").default, "1")
		self.assertEqual(conf.get_field("vuln_enabled").default, "0")
		self.assertEqual(conf.get_field("rmm_enabled").default, "0")


class TestStatusAndAssignment(ServicedeskTestCase):
	def test_lifecycle(self):
		name = self.ticket()
		self.assertEqual(self.status(name), ("Neu", "Open"))
		frappe.set_user(TECH)
		tickets.take(name)
		self.assertEqual(self.status(name), ("Zugewiesen", "Open"))
		self.assertTrue(
			frappe.db.exists("ToDo", {"reference_name": name, "allocated_to": TECH, "status": "Open"})
		)
		timer.start(name)
		self.assertEqual(self.status(name), ("In Bearbeitung", "Open"))
		tickets.set_status(name, "Geschlossen")
		self.assertEqual(self.status(name), ("Geschlossen", "Closed"))
		self.assertTrue(frappe.db.get_value("Issue", name, "sd_closed_on"))
		self.assertIsNone(timer.active(), "Die Uhr muss beim Schließen stehen bleiben")
		self.assertEqual(frappe.db.get_value("Issue", name, "sd_responsible"), TECH)

	def test_core_buttons_keep_status_in_sync(self):
		doc = frappe.get_doc("Issue", self.ticket())
		doc.status = "Closed"
		doc.save()
		self.assertEqual(doc.sd_status, "Geschlossen")
		doc.status = "Open"
		doc.save()
		self.assertEqual(doc.sd_status, "Neu")

	def test_sidebar_assignment_sets_responsible(self):
		from frappe.desk.form.assign_to import add, remove

		name = self.ticket()
		add({"doctype": "Issue", "name": name, "assign_to": [TECH]})
		self.assertEqual(
			frappe.db.get_value("Issue", name, ["sd_responsible", "sd_status"]), (TECH, "Zugewiesen")
		)
		remove("Issue", name, TECH)
		self.assertEqual(frappe.db.get_value("Issue", name, ["sd_responsible", "sd_status"]), (None, "Neu"))

	def test_change_of_responsible_moves_assignment(self):
		name = self.ticket()
		for user in (TECH, TECH2):
			frappe.set_user(user)
			tickets.take(name)
		todos = frappe.get_all("ToDo", {"reference_name": name, "status": "Open"}, pluck="allocated_to")
		self.assertEqual(todos, [TECH2])

	def test_customer_cannot_be_responsible(self):
		doc = frappe.get_doc("Issue", self.ticket())
		doc.sd_responsible = ANNA
		self.assertRaises(frappe.ValidationError, doc.save)


class TestTimer(ServicedeskTestCase):
	def test_start_takes_ticket_and_stop_writes_timesheet(self):
		name = self.ticket()
		frappe.set_user(TECH)
		running = timer.start(name)
		self.assertEqual(frappe.db.get_value("Issue", name, "sd_responsible"), TECH)
		frappe.db.set_value(
			"Ticket Time Entry", running["name"], "from_time", add_to_date(now_datetime(), minutes=-45)
		)
		entry = timer.stop()
		self.assertAlmostEqual(entry["hours"], 0.75, places=2)
		self.assertFalse(entry["sync_error"])
		sheet = frappe.get_doc("Timesheet", entry["timesheet"])
		self.assertEqual((sheet.docstatus, sheet.customer), (0, self.customer))
		self.assertEqual(sheet.employee, frappe.db.get_value("Employee", {"user_id": TECH}))
		self.assertEqual(sheet.time_logs[0].sd_issue, name)
		self.assertAlmostEqual(flt(sheet.time_logs[0].billing_amount), 75, delta=0.5)
		self.assertAlmostEqual(frappe.db.get_value("Issue", name, "sd_total_hours"), 0.75, places=2)

	def test_only_one_timer_per_user(self):
		first, second = self.ticket(), self.ticket()
		frappe.set_user(TECH)
		one = timer.start(first)
		self.assertEqual(timer.start(first)["name"], one["name"])
		timer.start(second)
		self.assertEqual(timer.active()["issue"], second)
		self.assertTrue(frappe.db.get_value("Ticket Time Entry", one["name"], "to_time"))
		timer.discard()

	def test_closed_ticket_cannot_be_started(self):
		name = self.ticket()
		tickets.set_status(name, "Geschlossen")
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, timer.start, name)

	def test_same_customer_and_month_share_one_timesheet(self):
		a = self.worked(self.ticket(), 10, ago=200)
		b = self.worked(self.ticket(), 10, ago=180)
		if a.from_time.month == b.from_time.month:
			self.assertEqual(a.timesheet, b.timesheet)
		c = self.worked(self.ticket(FREMD), 10, ago=160)
		self.assertNotEqual(b.timesheet, c.timesheet)

	def test_overlap_keeps_time_and_reports_reason(self):
		name = self.ticket()
		self.worked(name, 30, ago=100)
		entry = self.worked(name, 30, ago=90)
		self.assertTrue(entry.sync_error)
		self.assertFalse(entry.timesheet)
		self.assertAlmostEqual(entry.hours, 0.5, places=3)

	def test_billing_increment(self):
		self.assertEqual(round_up(0.25, 15), 0.25)
		self.assertEqual(round_up(0.26, 15), 0.5)
		self.assertEqual(round_up(0.1, 0), 0.1)
		frappe.db.set_single_value("Servicedesk Settings", "billing_increment", 15)
		frappe.clear_document_cache("Servicedesk Settings", "Servicedesk Settings")
		entry = self.worked(self.ticket(), 5, ago=300)
		self.assertEqual(entry.billing_hours, 0.25)
		# Dauer ändern, Takt bleibt gleich: ERPNext darf die Rundung nicht verwerfen
		frappe.set_user(TECH)
		timer.save_entry(
			entry.issue,
			entry.name,
			to_time=str(add_to_date(entry.from_time, minutes=8)),
			activity_type="Service",
		)
		row = frappe.db.get_value(
			"Timesheet Detail", {"sd_time_entry": entry.name}, ["hours", "billing_hours"], as_dict=True
		)
		self.assertAlmostEqual(row.hours, 8 / 60, places=3)
		self.assertEqual(row.billing_hours, 0.25)

	def test_changes_in_timesheet_come_back_to_ticket(self):
		entry = self.worked(self.ticket(), 30, ago=400)
		sheet = frappe.get_doc("Timesheet", entry.timesheet)
		row = next(r for r in sheet.time_logs if r.sd_time_entry == entry.name)
		row.to_time = add_to_date(get_datetime(row.from_time), minutes=20)
		row.hours = 20 / 60
		sheet.save()
		entry.reload()
		self.assertAlmostEqual(entry.hours, 20 / 60, places=3)
		self.assertAlmostEqual(frappe.db.get_value("Issue", entry.issue, "sd_total_hours"), 20 / 60, places=3)

	def test_booked_time_is_locked_and_cancel_releases(self):
		entry = self.worked(self.ticket(), 30, ago=500)
		sheet = frappe.get_doc("Timesheet", entry.timesheet)
		sheet.submit()
		entry.reload()
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, timer.save_entry, entry.issue, entry.name, description="x")
		self.assertRaises(frappe.ValidationError, timer.delete_entry, entry.name)
		frappe.set_user("Administrator")
		sheet.cancel()
		entry.reload()
		self.assertFalse(entry.timesheet)
		amended = frappe.copy_doc(sheet)
		amended.amended_from = sheet.name
		amended.docstatus = 0
		amended.insert()
		entry.reload()
		self.assertEqual(entry.timesheet, amended.name)

	def test_delete_entry_removes_row_and_empty_timesheet(self):
		frappe.db.set_single_value("Servicedesk Settings", "timesheet_period", "Tag")
		frappe.clear_document_cache("Servicedesk Settings", "Servicedesk Settings")
		entry = self.worked(self.ticket(FREMD), 5, user=TECH2, ago=3000)
		frappe.set_user(TECH2)
		timer.delete_entry(entry.name)
		self.assertFalse(frappe.db.exists("Timesheet", entry.timesheet))
		self.assertEqual(frappe.db.get_value("Issue", entry.issue, "sd_total_hours"), 0)

	def test_foreign_time_is_protected(self):
		entry = self.worked(self.ticket(), 5, ago=600)
		frappe.set_user(TECH2)
		self.assertRaises(
			frappe.PermissionError, timer.save_entry, entry.issue, entry.name, description="fremd"
		)

	def test_warning_is_sent_once(self):
		name = self.ticket()
		frappe.set_user(TECH)
		running = timer.start(name)
		frappe.db.set_value(
			"Ticket Time Entry", running["name"], "from_time", add_to_date(now_datetime(), hours=-9)
		)
		frappe.set_user("Administrator")
		with patch("servicedesk.utils.notify") as notify:
			timer.warn_long_running()
			timer.warn_long_running()
			self.assertEqual(notify.call_count, 1)
		frappe.set_user(TECH)
		timer.discard()


class TestPortal(ServicedeskTestCase):
	def test_ticket_belongs_to_existing_customer(self):
		name = self.ticket(issue_type="Incident")
		doc = frappe.get_doc("Issue", name)
		self.assertEqual((doc.customer, doc.raised_by, doc.owner), (self.customer, ANNA, ANNA))

	def test_colleague_sees_ticket_but_other_customer_does_not(self):
		name = self.ticket()
		frappe.set_user(BERT)
		self.assertEqual(portal.get_ticket(name).name, name)
		self.assertIn(name, [t.name for t in portal.list_tickets()["tickets"]])
		frappe.set_user(FREMD)
		self.assertNotIn(name, [t.name for t in portal.list_tickets("alle", name)["tickets"]])
		for call in (
			lambda: portal.get_ticket(name),
			lambda: portal.reply(name, "hallo"),
			lambda: portal.close(name),
			lambda: portal.download(name, "x"),
		):
			self.assertRaises(frappe.PermissionError, call)

	def test_guest_is_rejected(self):
		name = self.ticket()
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, portal.get_ticket, name)
		self.assertRaises(frappe.PermissionError, portal.create_ticket, "a", "b")

	def test_customer_cannot_use_foreign_customer_type_or_device(self):
		device = frappe.new_doc("Servicedesk Device")
		device.update({"hostname": "FREMD-PC", "customer": self.other})
		device.insert()
		frappe.set_user(ANNA)
		self.assertRaises(frappe.PermissionError, portal.create_ticket, "a", "b", customer=self.other)
		self.assertRaises(frappe.PermissionError, portal.create_ticket, "a", "b", device=device.name)
		self.assertRaises(frappe.ValidationError, portal.create_ticket, "a", "b", issue_type="Major Incident")

	def test_customer_has_no_staff_api(self):
		name = self.ticket()
		frappe.set_user(ANNA)
		self.assertRaises(frappe.PermissionError, timer.start, name)
		self.assertRaises(frappe.PermissionError, timer.entries, name)
		self.assertRaises(frappe.PermissionError, tickets.take, name)
		self.assertRaises(frappe.PermissionError, tickets.reply, name, "x")
		self.assertIsNone(timer.active())

	def test_input_is_escaped(self):
		name = self.ticket(description="<script>alert(1)</script> Zeile\nzwei")
		frappe.set_user(ANNA)
		html = "".join(m["content"] for m in portal.get_thread(portal.get_ticket(name)))
		self.assertNotIn("<script", html)
		self.assertIn("alert(1)", html)

	def test_reply_reopens_closed_ticket_and_informs_responsible(self):
		name = self.ticket()
		frappe.set_user(TECH)
		tickets.take(name)
		tickets.set_status(name, "Geschlossen")
		frappe.set_user(ANNA)
		portal.reply(name, "Geht immer noch nicht")
		self.assertEqual(self.status(name), ("Zugewiesen", "Open"))
		self.assertEqual(frappe.db.get_value("Issue", name, "customer"), self.customer)
		self.assertTrue(
			frappe.db.exists("ToDo", {"reference_name": name, "allocated_to": TECH, "status": "Open"})
		)

	def test_customer_can_close(self):
		name = self.ticket()
		frappe.set_user(ANNA)
		portal.close(name)
		self.assertEqual(self.status(name), ("Geschlossen", "Closed"))
		self.assertEqual(frappe.db.get_value("Issue", name, "customer"), self.customer)

	def test_internal_content_stays_internal(self):
		name = self.ticket()
		doc = frappe.get_doc("Issue", name)
		doc.add_comment("Comment", "INTERNER KOMMENTAR")
		frappe.get_doc(
			{
				"doctype": "Communication",
				"communication_type": "Communication",
				"sent_or_received": "Sent",
				"sender": "support@example.com",
				"recipients": "lieferant@example.com",
				"content": "EINKAUFSPREIS",
				"subject": "x",
				"reference_doctype": "Issue",
				"reference_name": name,
			}
		).insert()
		secret = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "intern.txt",
				"content": b"geheim",
				"is_private": 1,
				"attached_to_doctype": "Issue",
				"attached_to_name": name,
			}
		).insert()
		frappe.set_user(TECH)
		tickets.reply(name, "<p>Wir kommen morgen.</p>", send_email=0)
		frappe.set_user(ANNA)
		issue = portal.get_ticket(name)
		html = "".join(m["content"] for m in portal.get_thread(issue))
		self.assertIn("Wir kommen morgen", html)
		self.assertNotIn("INTERNER KOMMENTAR", html)
		self.assertNotIn("EINKAUFSPREIS", html)
		self.assertEqual(portal.get_customer_files(issue), [])
		self.assertRaises(frappe.PermissionError, portal.download, name, secret.name)

		# Erst die ausdrückliche Freigabe macht die Datei sichtbar
		frappe.set_user(TECH)
		tickets.reply(name, "anbei", send_email=0, files=[secret.name])
		frappe.set_user(ANNA)
		shared = [f for m in portal.get_thread(portal.get_ticket(name)) for f in m["files"]]
		portal.download(name, shared[0]["name"])
		self.assertIn(frappe.local.response.filecontent, ("geheim", b"geheim"))

	def test_upload_rules(self):
		name = self.ticket()
		frappe.set_user(ANNA)
		issue = portal.get_ticket(name)
		file = portal.store_file(issue, "../../foto.log", b"abc")
		self.assertTrue(frappe.db.get_value("File", file, "is_private"))
		self.assertEqual([f["name"] for f in portal.get_customer_files(issue)], [file])
		for bad in ("x.html", "x.exe", "x.svg", "ohne"):
			self.assertRaises(frappe.ValidationError, portal.store_file, issue, bad, b"abc")

	def test_reply_survives_mail_failure(self):
		name = self.ticket()
		frappe.set_user(TECH)
		with patch("frappe.sendmail", side_effect=frappe.OutgoingEmailError("kein Konto")):
			result = tickets.reply(name, "Antwort", send_email=1)
		self.assertIn("kein Konto", result["email_error"])
		self.assertTrue(frappe.db.exists("Communication", result["communication"]))

	def test_pages_render(self):
		from frappe.website.serve import get_response

		# Die Testumgebung baut keine Assets
		frappe.local.assets_json = frappe._dict()
		name = self.ticket(subject="Seite <b>rendern</b>")
		frappe.set_user(ANNA)
		for path, form, expected in (
			("servicedesk", {}, name),
			("servicedesk/neu", {}, "Incident"),
			("servicedesk/ticket", {"name": name}, "In Bearbeitung"),
		):
			with self.subTest(path=path):
				frappe.local.form_dict = frappe._dict(form)
				set_request(method="GET", path=path)
				response = get_response(path)
				html = response.get_data(as_text=True)
				self.assertEqual(response.status_code, 200, html[-1500:])
				self.assertIn(expected, html)
				self.assertNotIn("<b>rendern</b>", html)

	def test_create_portal_access(self):
		result = tickets.create_portal_access(self.other, "Neu.Kunde@example.com", "Neu", send_welcome=0)
		self.assertEqual(result["user"], "neu.kunde@example.com")
		frappe.set_user(result["user"])
		self.assertEqual(portal.get_customers(), [self.other])
		frappe.set_user("Administrator")
		self.assertRaises(frappe.ValidationError, tickets.create_portal_access, self.other, TECH, "x")
		frappe.set_user(TECH)
		self.assertRaises(
			frappe.PermissionError, tickets.create_portal_access, self.other, "a@example.com", "x"
		)


class TestCustomerReport(ServicedeskTestCase):
	def report(self, **kwargs):
		doc = frappe.new_doc("Servicedesk Customer Report")
		doc.update({"customer": self.customer, "from_date": nowdate(), "to_date": nowdate(), **kwargs})
		doc.insert()
		return doc

	def test_contains_tickets_with_times(self):
		incident = self.ticket(issue_type="Incident", subject="Server steht")
		change = self.ticket(issue_type="Change Request", subject="Neues Postfach")
		foreign = self.ticket(FREMD, subject="Anderer Kunde")
		self.worked(incident, 1, ago=2, description="Netzteil getauscht")
		report = self.report(from_date=add_to_date(nowdate(), days=-1)).get_report()
		names = [t.name for t in report.tickets]
		self.assertIn(incident, names)
		self.assertIn(change, names)
		self.assertNotIn(foreign, names)
		row = next(t for t in report.tickets if t.name == incident)
		self.assertEqual(row.entries[0].description, "Netzteil getauscht")
		self.assertAlmostEqual(report.total.hours, sum(t.hours for t in report.tickets))

	def test_type_filter_and_print_format(self):
		incident = self.ticket(issue_type="Incident", subject="Nur <i>Störung</i>")
		change = self.ticket(issue_type="Change Request", subject="Änderung")
		self.worked(incident, 1, ago=5, description="Kabel <b>neu</b>")
		doc = self.report(from_date=add_to_date(nowdate(), days=-1), issue_types=[{"issue_type": "Incident"}])
		set_request(method="GET", path="/printview")
		frappe.local.assets_json = frappe._dict()
		html = frappe.get_print(doc.doctype, doc.name, "Servicedesk Kundenauswertung")
		self.assertIn(incident, html)
		self.assertNotIn(change, html)
		self.assertIn("Kabel &lt;b&gt;neu&lt;/b&gt;", html)
		self.assertNotIn("<i>Störung</i>", html)
		self.assertIn("Servicebericht", doc.get_preview())

	def test_period_is_checked(self):
		self.assertRaises(frappe.ValidationError, self.report, from_date="2026-02-01", to_date="2026-01-01")


AGENT = {
	"agent_id": "abc123",
	"hostname": "SRV-01",
	"client_name": "SD Kunde Eins",
	"site_name": "Wien",
	"monitoring_type": "server",
	"status": "online",
	"last_seen": "2026-07-01T10:00:00.123456Z",
	"operating_system": "Windows Server 2025",
	"cpu_model": ["Xeon"],
	"physical_disks": ["Samsung 1TB"],
	"local_ips": "10.0.0.5",
	"checks": {"failing": 2},
	"needs_reboot": True,
	"logged_username": "-",
}


class TestTacticalRMM(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		conf = frappe.get_doc("Servicedesk Settings")
		conf.update(
			{
				"rmm_enabled": 1,
				"rmm_api_url": "https://api.example.com/",
				"rmm_web_url": "https://rmm.example.com",
				"rmm_api_key": "test-key",
			}
		)
		conf.save()

	def sync(self, agents, status=200):
		response = MagicMock(status_code=status)
		response.json.return_value = agents
		with patch("servicedesk.integrations.tactical_rmm.requests.request", return_value=response) as get:
			result = tactical_rmm.sync()
		self.assertEqual(get.call_args.args, ("GET", "https://api.example.com/agents/"))
		self.assertEqual(get.call_args.kwargs["headers"]["X-API-KEY"], "test-key")
		self.assertFalse(get.call_args.kwargs["allow_redirects"])
		return result

	def device(self, agent_id="abc123"):
		return frappe.get_doc("Servicedesk Device", {"agent_id": agent_id})

	def test_create_update_and_remove(self):
		self.sync([AGENT, {**AGENT, "agent_id": "def456", "hostname": "PC-02", "client_name": "Unbekannt"}])
		device = self.device()
		self.assertEqual(
			(device.customer, device.device_type, device.status, device.checks_failing),
			(self.customer, "Server", "Online", 2),
		)
		self.assertEqual(device.logged_in_user, "")
		self.assertEqual(self.device("def456").customer, None)
		mapping = {r.rmm_client: r.customer for r in frappe.get_doc("Servicedesk Settings").rmm_clients}
		self.assertEqual(mapping, {"SD Kunde Eins": self.customer, "Unbekannt": None})

		self.sync([{**AGENT, "hostname": "SRV-NEU", "status": "overdue"}])
		self.assertEqual((self.device().hostname, self.device().status), ("SRV-NEU", "Überfällig"))
		self.assertEqual(self.device("def456").active, 0)
		self.assertEqual(frappe.db.count("Servicedesk Device", {"agent_id": "abc123"}), 1)

	def test_empty_answer_does_not_deactivate(self):
		self.sync([AGENT])
		self.sync([])
		self.assertEqual(self.device().active, 1)

	def test_errors_are_readable(self):
		self.assertRaises(frappe.ValidationError, self.sync_only, 401, {})
		self.assertRaises(frappe.ValidationError, self.sync_only, 200, {"kein": "array"})

	def sync_only(self, status, body):
		response = MagicMock(status_code=status)
		response.json.return_value = body
		with patch("servicedesk.integrations.tactical_rmm.requests.request", return_value=response):
			tactical_rmm.sync()

	def test_http_is_refused(self):
		conf = frappe.get_doc("Servicedesk Settings")
		conf.rmm_api_url = "http://api.example.com"
		self.assertRaises(frappe.ValidationError, conf.save)

	def test_links_and_device_customer_check(self):
		self.sync([AGENT])
		device = self.device()
		self.assertEqual(
			tactical_rmm.get_links(device.name)["control"], "https://rmm.example.com/takecontrol/abc123"
		)
		issue = frappe.get_doc("Issue", self.ticket(FREMD))
		issue.sd_device = device.name
		self.assertRaises(frappe.ValidationError, issue.save)
