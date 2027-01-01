import json
from unittest.mock import patch

import frappe
from frappe.email.receive import InboundMail
from frappe.utils import add_days, add_to_date, flt, getdate, now_datetime, nowdate

from servicedesk import approval, contracts, recurring
from servicedesk.api import knowledge, portal, tickets, timer
from servicedesk.integrations import rmm_alerts, vulnerabilities
from servicedesk.tests.setup import make_user
from servicedesk.tests.test_servicedesk import ANNA, BERT, FREMD, TECH, ServicedeskTestCase

BOX = "support@sd-test.example"


def configure(**values):
	conf = frappe.get_doc("Servicedesk Settings")
	conf.update(values)
	conf.save()
	return conf


class TestWaiting(ServicedeskTestCase):
	def test_waiting_pauses_and_answer_resumes(self):
		name = self.ticket()
		frappe.set_user(TECH)
		timer.start(name)
		tickets.reply(name, "<p>Welche Lampe blinkt?</p>", send_email=0, wait=1)
		self.assertEqual(self.status(name), ("Wartet auf Kunde", "On Hold"))
		self.assertIsNone(timer.active(), "Beim Warten darf keine Uhr laufen")
		frappe.set_user(ANNA)
		portal.reply(name, "Die rote")
		self.assertEqual(self.status(name), ("Zugewiesen", "Open"))

	def test_core_hold_becomes_waiting(self):
		doc = frappe.get_doc("Issue", self.ticket())
		doc.status = "On Hold"
		doc.save()
		self.assertEqual(doc.sd_status, "Wartet auf Kunde")
		doc.sd_status = "In Bearbeitung"
		doc.save()
		self.assertEqual(doc.status, "Open")

	def test_colleague_mail_does_not_reopen(self):
		name = self.ticket()
		tickets.set_status(name, "Geschlossen")
		comm = frappe.new_doc("Communication")
		comm.update(
			{
				"communication_type": "Communication",
				"sent_or_received": "Received",
				"subject": "Notiz",
				"sender": TECH,
				"content": "NUR INTERN",
				"reference_doctype": "Issue",
				"reference_name": name,
			}
		)
		comm.insert(ignore_permissions=True)
		self.assertEqual(self.status(name), ("Geschlossen", "Closed"))
		frappe.set_user(ANNA)
		self.assertNotIn("NUR INTERN", str(portal.get_thread(portal.get_ticket(name))))


class TestApproval(ServicedeskTestCase):
	def approval(self, name):
		return frappe.db.get_value("Issue", name, "sd_approval")

	def test_customer_decides(self):
		name = self.ticket(issue_type="Change Request")
		self.assertEqual(self.approval(name), approval.PENDING)
		frappe.set_user(TECH)
		self.assertRaises(frappe.ValidationError, timer.start, name)
		frappe.set_user(ANNA)
		self.assertRaises(frappe.ValidationError, portal.decide, name, 1)
		frappe.set_user(TECH)
		tickets.take(name)
		tickets.request_approval(name, "Neue Firewall, 480 €\nAusfall 1 Stunde")
		self.assertEqual(self.status(name)[0], "Wartet auf Kunde")
		frappe.set_user(FREMD)
		self.assertRaises(frappe.PermissionError, portal.decide, name, 1)
		frappe.set_user(ANNA)
		self.assertRaises(frappe.ValidationError, portal.decide, name, 0, "")
		portal.decide(name, 1, "Passt")
		self.assertRaises(frappe.ValidationError, portal.decide, name, 0, "Doch nicht")
		doc = frappe.get_doc("Issue", name)
		self.assertEqual((doc.sd_approval, doc.sd_approval_note), (approval.APPROVED, "Passt"))
		self.assertEqual((doc.sd_status, doc.customer), ("Zugewiesen", self.customer))
		frappe.set_user(TECH)
		timer.start(name)
		self.assertEqual(self.status(name)[0], "In Bearbeitung")

	def test_own_approval(self):
		name = self.ticket(issue_type="Change Request")
		frappe.set_user(TECH)
		tickets.decide(name, 1, "telefonisch bestätigt")
		timer.start(name)
		self.assertEqual(self.approval(name), approval.APPROVED)

	def test_rejection_blocks_and_new_request_resets(self):
		name = self.ticket(issue_type="Change Request")
		frappe.set_user(TECH)
		tickets.decide(name, 0, "zu teuer")
		self.assertRaises(frappe.ValidationError, timer.start, name)
		tickets.request_approval(name, "Günstigere Variante")
		self.assertEqual(self.approval(name), approval.PENDING)

	def test_other_types_need_none(self):
		self.assertFalse(self.approval(self.ticket(issue_type="Incident")))


class TestLinkedAndInternal(ServicedeskTestCase):
	def test_close_and_reply_to_all(self):
		parent, own, foreign = self.ticket(), self.ticket(), self.ticket(FREMD)
		for child in (own, foreign):
			frappe.db.set_value("Issue", child, "sd_parent", parent)
		self.assertEqual(len(tickets.context(parent)["children"]), 2)
		frappe.set_user(TECH)
		tickets.reply(parent, "<p>Leitung wird repariert</p>", send_email=0, linked=1)
		frappe.set_user(FREMD)
		self.assertIn("Leitung wird repariert", str(portal.get_thread(portal.get_ticket(foreign))))
		self.assertRaises(frappe.PermissionError, portal.get_ticket, parent)
		frappe.set_user(TECH)
		tickets.set_status(parent, "Geschlossen", linked=1)
		for name in (parent, own, foreign):
			self.assertEqual(self.status(name)[0], "Geschlossen")

	def test_only_one_level(self):
		a, b, c = (frappe.get_doc("Issue", self.ticket()) for _i in range(3))
		b.sd_parent = a.name
		b.save()
		c.sd_parent = b.name
		self.assertRaises(frappe.ValidationError, c.save)
		a.reload()
		a.sd_parent = c.name
		self.assertRaises(frappe.ValidationError, a.save)

	def test_internal_ticket_is_invisible(self):
		name = self.ticket()
		frappe.db.set_value("Issue", name, "sd_internal", 1)
		frappe.set_user(ANNA)
		self.assertRaises(frappe.PermissionError, portal.get_ticket, name)
		self.assertNotIn(name, [t.name for t in portal.list_tickets("alle", name)["tickets"]])

	def test_text_block(self):
		frappe.set_user(TECH)
		doc = frappe.new_doc("Servicedesk Text Block")
		doc.update({"title": "SD Test", "content": "<p>Hallo {kunde}, zu {ticket}: {betreff}</p>"})
		doc.insert()
		name = self.ticket(subject="A <b>B</b>")
		html = tickets.render_text_block(name, "SD Test")
		self.assertIn(f"SD Kunde Eins, zu {name}", html)
		self.assertNotIn("<b>", html)


class TestContracts(ServicedeskTestCase):
	def contract(self, **values):
		doc = frappe.new_doc("Servicedesk Contract")
		doc.update(
			{
				"title": "Wartung",
				"customer": self.customer,
				"start_date": add_days(nowdate(), -60),
				# Ganze Laufzeit, damit der Test auch am Monatswechsel gilt
				"period": "Gesamte Laufzeit",
				"included_hours": 1,
				**values,
			}
		)
		doc.insert()
		return doc

	def row(self, entry):
		return frappe.get_doc("Timesheet Detail", {"sd_time_entry": entry.name})

	def test_quota_first_then_billing(self):
		self.contract()
		name = self.ticket()
		first = self.worked(name, 45, ago=200)
		second = self.worked(name, 30, ago=100)
		self.assertAlmostEqual(first.contract_hours, 0.75, 3)
		self.assertEqual(first.billing_hours, 0)
		self.assertAlmostEqual(second.contract_hours, 0.25, 3)
		self.assertAlmostEqual(second.billing_hours, 0.25, 3)
		self.assertEqual(self.row(first).is_billable, 0)
		self.assertAlmostEqual(flt(self.row(second).billing_hours), 0.25, 3)

		sheet = frappe.get_doc("Timesheet", first.timesheet)
		sheet.save()
		first.reload()
		self.assertEqual((first.is_billable, first.billing_hours), (1, 0))
		self.assertAlmostEqual(first.contract_hours, 0.75, 3)

	def test_redistribute_after_delete(self):
		contract = self.contract()
		name = self.ticket()
		first, second = self.worked(name, 60, ago=300), self.worked(name, 30, ago=100)
		self.assertAlmostEqual(second.billing_hours, 0.5, 3)
		first.delete()
		contract.redistribute()
		second.reload()
		self.assertAlmostEqual(second.contract_hours, 0.5, 3)
		self.assertEqual(second.billing_hours, 0)

	def test_not_billable_and_other_type_skip_quota(self):
		self.contract(issue_types=[{"issue_type": "Incident"}])
		free = self.worked(self.ticket(issue_type="Incident"), 30, ago=300, is_billable=0)
		other = self.worked(self.ticket(issue_type="Service Request"), 30, ago=100)
		self.assertEqual((free.contract, flt(free.contract_hours)), (None, 0))
		self.assertAlmostEqual(other.billing_hours, 0.5, 3)

	def test_warning_once_per_level(self):
		contract = self.contract()
		name = self.ticket()
		self.worked(name, 50, ago=300)
		contract.reload()
		self.assertTrue(contract.last_warning.endswith("|80"))
		self.worked(name, 30, ago=100)
		contract.reload()
		self.assertTrue(contract.last_warning.endswith("|100"))

	def test_overlap_is_refused(self):
		self.contract()
		self.assertRaises(frappe.ValidationError, self.contract)

	def test_periods_and_carry_over(self):
		doc = frappe._dict(period="Quartal", start_date="2026-01-01", end_date=None)
		self.assertEqual(
			contracts.get_period(doc, "2026-05-31"), (getdate("2026-04-01"), getdate("2026-06-30"))
		)
		doc.update({"name": "x", "title": "x", "period": "Monat", "carry_over": 1, "included_hours": 10})
		with patch("servicedesk.contracts.used", side_effect=[4, 3]):
			state = contracts.status(doc, "2026-03-15")
		self.assertEqual((state.carried, state.total, state.used, state.remaining), (6, 16, 3, 13))
		with patch("servicedesk.contracts.used", side_effect=[3]):
			self.assertEqual(contracts.status(doc, "2026-01-15").carried, 0)

	def test_portal_and_report(self):
		self.contract()
		self.worked(self.ticket(), 30)
		frappe.set_user(ANNA)
		self.assertEqual([c.title for c in portal.get_contracts()], ["Wartung"])
		frappe.set_user(FREMD)
		self.assertEqual(portal.get_contracts(), [])
		frappe.set_user("Administrator")
		report = frappe.new_doc("Servicedesk Customer Report")
		report.update({"customer": self.customer, "from_date": add_days(nowdate(), -3), "to_date": nowdate()})
		report.insert()
		data = report.get_report()
		self.assertAlmostEqual(data.total.contract_hours, 0.5, 3)
		self.assertEqual(len(data.contracts), 1)
		self.assertIn("im Vertrag", report.get_preview())


class TestRecurring(ServicedeskTestCase):
	def test_dates(self):
		after = recurring.next_after
		self.assertEqual(after("2026-01-31", "Monatlich", "2026-02-28"), getdate("2026-03-31"))
		self.assertEqual(after("2026-01-31", "Monatlich", "2026-01-31"), getdate("2026-02-28"))
		self.assertEqual(after("2024-02-29", "Jährlich", "2026-03-01"), getdate("2027-02-28"))
		self.assertEqual(after("2026-01-01", "Wöchentlich", "2026-01-08"), getdate("2026-01-15"))
		self.assertEqual(after("2026-05-01", "Quartalsweise", "2026-04-01"), getdate("2026-05-01"))

	def test_create_and_skip(self):
		doc = frappe.new_doc("Servicedesk Recurring Ticket")
		doc.update(
			{
				"subject": "Serverwartung",
				"customer": self.customer,
				"frequency": "Täglich",
				"start_date": nowdate(),
				"responsible": TECH,
			}
		)
		doc.insert()
		self.assertEqual(getdate(doc.next_date), getdate(nowdate()))
		recurring.create_due()
		doc.reload()
		first = doc.last_issue
		issue = frappe.get_doc("Issue", first)
		self.assertEqual((issue.customer, issue.sd_status), (self.customer, "Zugewiesen"))
		self.assertEqual(getdate(doc.next_date), getdate(add_days(nowdate(), 1)))

		doc.db_set("next_date", add_days(nowdate(), -5))
		recurring.create_due()
		doc.reload()
		self.assertEqual(doc.last_issue, first, "Das vorige Ticket ist noch offen")
		tickets.set_status(first, "Geschlossen")
		doc.db_set("next_date", add_days(nowdate(), -5))
		recurring.create_due()
		doc.reload()
		self.assertNotEqual(doc.last_issue, first)


class TestMail(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		# send_mail fängt Fehler ab, damit keine Antwort verloren geht. Im Test sollen sie auffallen
		patcher = patch("servicedesk.utils.frappe.log_error", side_effect=self.show_error)
		patcher.start()
		self.addCleanup(patcher.stop)
		if not frappe.db.exists("Email Account", "SD Support"):
			frappe.get_doc(
				{
					"doctype": "Email Account",
					"email_account_name": "SD Support",
					"email_id": BOX,
					"enable_incoming": 1,
					"enable_outgoing": 1,
					"default_outgoing": 1,
					"append_to": "Issue",
					"email_server": "imap.sd-test.example",
					"smtp_server": "smtp.sd-test.example",
					"password": "x",
				}
			).insert()
		configure(
			email_account="SD Support", mail_on_create=1, mail_on_status=1, mail_on_close=1, mail_staff=1
		)

	def show_error(self, title=None, *args, **kwargs):
		print(title, frappe.get_traceback())

	def queue(self, issue, to):
		names = frappe.get_all(
			"Email Queue",
			{"reference_doctype": "Issue", "reference_name": issue},
			pluck="name",
			order_by="creation",
		)
		docs = [frappe.get_doc("Email Queue", n) for n in names]
		return [d for d in docs if to in [r.recipient for r in d.recipients]]

	def receive(self, sender, subject, body, reply_to=None):
		headers = [
			f"From: Test <{sender}>",
			f"To: {BOX}",
			f"Subject: {subject}",
			f"Message-ID: <{frappe.generate_hash(length=12)}@kunde.example>",
			"Date: Mon, 05 Jan 2026 10:00:00 +0100",
			"Content-Type: text/html; charset=utf-8",
		]
		if reply_to:
			headers.append(f"In-Reply-To: <{reply_to}>")
		raw = "\r\n".join([*headers, "", body])
		frappe.set_user("Administrator")
		account = frappe.get_doc("Email Account", "SD Support")
		return InboundMail(raw.encode(), account, frappe.generate_hash(length=6), 1).process()

	def test_new_ticket_by_mail(self):
		comm = self.receive(ANNA, "Laptop startet nicht", "<p>Bleibt schwarz</p>")
		issue = frappe.get_doc("Issue", comm.reference_name)
		self.assertEqual((issue.customer, issue.raised_by, issue.sd_status), (self.customer, ANNA, "Neu"))
		mails = self.queue(issue.name, ANNA)
		self.assertEqual(len(mails), 1)
		self.assertIn(BOX, mails[0].sender)
		self.assertIn("Auto-Submitted: auto-generated", mails[0].message)
		self.assertEqual(len(self.queue(issue.name, TECH)), 1)

	def test_reply_lands_in_ticket_without_quote(self):
		name = self.ticket()
		frappe.set_user(TECH)
		tickets.take(name)
		tickets.reply(name, "<p>Welcher Drucker?</p>", wait=1)
		sent = self.queue(name, ANNA)[-1]
		self.assertIn("Reply-To", sent.message)
		quote = "<p>Der im Büro</p><blockquote>Bitte antworten Sie oberhalb dieser Zeile<p>Welcher Drucker?</p></blockquote>"
		before = frappe.db.count("Issue")
		comm = self.receive(ANNA, "Re: egal", quote, reply_to=sent.message_id)
		self.assertEqual((comm.reference_name, frappe.db.count("Issue")), (name, before))
		self.assertEqual(self.status(name), ("Zugewiesen", "Open"))
		frappe.set_user(ANNA)
		last = portal.get_thread(portal.get_ticket(name))[-1]
		self.assertIn("Der im Büro", last["content"])
		self.assertNotIn("Welcher Drucker", last["content"])

	def test_number_in_subject_is_enough_for_colleagues_only(self):
		name = self.ticket()
		before = frappe.db.count("Issue")
		comm = self.receive(BERT, f"AW: Drucker geht nicht (#{name})", "<p>Bei mir auch</p>")
		self.assertEqual((comm.reference_name, frappe.db.count("Issue")), (name, before))
		foreign = self.receive(FREMD, f"AW: Drucker geht nicht (#{name})", "<p>Lass mich rein</p>")
		self.assertNotEqual(foreign.reference_name, name)

	def test_status_mails_and_no_duplicates(self):
		name = self.ticket()
		self.assertEqual(len(self.queue(name, ANNA)), 1)
		frappe.set_user(TECH)
		timer.start(name)
		self.assertEqual(len(self.queue(name, ANNA)), 2)
		tickets.reply(name, "<p>Fertig</p>", close=1)
		self.assertEqual(len(self.queue(name, ANNA)), 3, "Antwort und Schließen ergeben nur eine E-Mail")

	def test_ticket_by_technician_reaches_customer_not_himself(self):
		frappe.set_user(TECH)
		issue = frappe.new_doc("Issue")
		issue.update({"subject": "Anruf von FREMD", "customer": self.other})
		issue.insert()
		self.assertEqual(issue.raised_by, TECH)
		tickets.reply(issue.name, "<p>Wir kümmern uns</p>")
		self.assertEqual(len(self.queue(issue.name, FREMD)), 1)
		frappe.set_user(FREMD)
		self.assertIn("Wir kümmern uns", str(portal.get_thread(portal.get_ticket(issue.name))))

	def test_robots_get_no_confirmation(self):
		comm = self.receive("noreply@shop.example", "Ihre Bestellung", "<p>x</p>")
		self.assertEqual(self.queue(comm.reference_name, "noreply@shop.example"), [])

	def test_setup_check(self):
		conf = frappe.get_doc("Servicedesk Settings")
		self.assertFalse([p for p in conf.check_mail() if "Zeitplaner" not in p])
		conf.email_account = None
		self.assertIn("kein Support-Postfach", conf.check_mail()[0])


class TestAlerts(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		configure(
			rmm_enabled=1,
			rmm_api_url="https://api.example.com",
			rmm_api_key="k",
			rmm_alerts=1,
			rmm_alert_delay=10,
			rmm_alert_close=1,
			rmm_alert_internal=1,
		)
		frappe.db.set_single_value(
			"Servicedesk Settings", "rmm_alerts_since", add_to_date(now_datetime(), days=-1)
		)
		frappe.clear_document_cache("Servicedesk Settings", "Servicedesk Settings")
		self.device = frappe.new_doc("Servicedesk Device")
		self.device.update({"hostname": "SRV-A", "agent_id": "agent-a", "customer": self.customer})
		self.device.insert()

	def alert(self, id, minutes=30, **values):
		from zoneinfo import ZoneInfo

		from frappe.utils.data import get_system_timezone

		local = add_to_date(now_datetime(), minutes=-minutes).replace(tzinfo=ZoneInfo(get_system_timezone()))
		return {
			"id": id,
			"agent_id": "agent-a",
			"hostname": "SRV-A",
			"message": "SRV-A ist offline",
			"severity": "error",
			"resolved": False,
			"alert_time": local.astimezone(ZoneInfo("UTC")).isoformat(),
			**values,
		}

	def sync(self, *rows):
		with patch("servicedesk.integrations.rmm_alerts.fetch", return_value=list(rows)) as fetch:
			rmm_alerts.sync()
		self.assertEqual(fetch.call_args.args[:2], ("/alerts/", "PATCH"))

	def issue_of(self, id):
		return frappe.db.get_value("Servicedesk RMM Alert", str(id), "issue")

	def test_create_group_and_close(self):
		self.sync(self.alert(1), self.alert(2, minutes=5), self.alert(3, minutes=3000))
		name = self.issue_of(1)
		issue = frappe.get_doc("Issue", name)
		self.assertEqual(
			(issue.customer, issue.sd_device, issue.sd_internal), (self.customer, self.device.name, 1)
		)
		self.assertEqual(issue.subject, "SRV-A ist offline")
		self.assertIsNone(self.issue_of(2), "zu frisch")
		self.assertIsNone(self.issue_of(3), "vor dem Einschalten")
		self.sync(self.alert(1), self.alert(2, minutes=20))
		self.assertEqual(self.issue_of(2), name, "Gleicher Alarm, gleiches Ticket")
		self.sync(self.alert(1, resolved=True), self.alert(2, minutes=20))
		self.assertEqual(self.status(name)[0], "Neu")
		self.sync(self.alert(1, resolved=True), self.alert(2, minutes=20, resolved=True))
		self.assertEqual(self.status(name)[0], "Geschlossen")

	def test_worked_ticket_stays_open(self):
		self.sync(self.alert(4))
		frappe.set_user(TECH)
		tickets.take(self.issue_of(4))
		frappe.set_user("Administrator")
		self.sync(self.alert(4, resolved=True))
		self.assertEqual(self.status(self.issue_of(4))[0], "Zugewiesen")

	def test_switching_on_ignores_old_alerts(self):
		configure(rmm_alerts=0)
		self.assertGreater(configure(rmm_alerts=1).rmm_alerts_since, add_to_date(now_datetime(), minutes=-1))


def cve(id, score, criteria="cpe:2.3:a:7-zip:7-zip:*:*:*:*:*:*:*:*", node=None, **limits):
	nodes = [{"cpeMatch": [{"vulnerable": True, "criteria": criteria, **limits}]}]
	config = {"nodes": nodes}
	if node:
		nodes.append({"cpeMatch": [{"vulnerable": False, "criteria": node}]})
		config["operator"] = "AND"
	metrics = {"cvssMetricV31": [{"cvssData": {"baseScore": score}}], "ssvcV203": [{"ssvcData": {}}]}
	return {"id": id, "vulnStatus": "Analyzed", "metrics": metrics, "configurations": [config]}


CVES = [
	cve("CVE-2024-0001", 7.8, versionEndExcluding="24.07"),
	cve("CVE-2025-0002", 5.0, versionEndExcluding="24.09"),
	cve("CVE-2008-0003", 10.0),
	cve("CVE-2025-0004", 10.0, node="cpe:2.3:o:apple:macos:-:*:*:*:*:*:*:*", versionEndExcluding="99"),
	cve(
		"CVE-2025-0005",
		10.0,
		criteria="cpe:2.3:a:7-zip:7-zip:*:*:*:*:*:android:*:*",
		versionEndExcluding="99",
	),
	cve("CVE-2025-0006", 10.0, criteria="cpe:2.3:a:andere:7-zip:*:*:*:*:*:*:*:*", versionEndExcluding="99"),
]


class TestVulnerabilities(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		for name in frappe.get_all("Servicedesk Device", {"agent_id": ["is", "set"]}, pluck="name"):
			frappe.db.set_value("Servicedesk Device", name, "active", 0)
		configure(vuln_tickets=1, vuln_min_score=7, vuln_internal=1)
		for host, customer in (("V-1", self.customer), ("V-2", self.customer), ("V-3", self.other)):
			doc = frappe.new_doc("Servicedesk Device")
			doc.update({"hostname": host, "agent_id": f"agent-{host}", "customer": customer})
			doc.insert()

	def run_check(self, installed, exploited=()):
		def fetch(path):
			host = path.split("agent-")[1].strip("/")
			software = [{"name": n, "version": v} for n, v in installed.get(host, [])]
			return {"agent": 1, "software": software}

		frappe.db.set_value("Servicedesk Software Version", {"name": ["is", "set"]}, "checked_on", None)
		with (
			patch("servicedesk.integrations.vulnerabilities.fetch", side_effect=fetch),
			patch("servicedesk.integrations.vulnerabilities.query", return_value=CVES) as query,
			patch("servicedesk.integrations.vulnerabilities.load_exploited", return_value=set(exploited)),
		):
			text = vulnerabilities.run()
		self.queries = query.call_args_list
		return text

	def open_tickets(self, customer):
		return frappe.get_all(
			"Issue",
			{"sd_source": "Schwachstellen", "customer": customer, "sd_status": ["!=", "Geschlossen"]},
			pluck="name",
		)

	def test_filter(self):
		rate = vulnerabilities.evaluate
		old = rate(CVES, "7-zip:7-zip", "22.01.00.0", {"CVE-2025-0002"})
		self.assertEqual((old["cve_count"], old["max_score"], old["fixed_in"]), (2, 7.8, "24.09"))
		self.assertEqual(old["exploited"], 1)
		self.assertTrue(old["cves"].startswith("CVE-2025-0002"))
		self.assertEqual(rate(CVES, "7-zip:7-zip", "24.08", set())["cve_count"], 1)
		self.assertEqual(rate(CVES, "7-zip:7-zip", "24.09", set())["cve_count"], 0)

	def test_name_matching(self):
		products = vulnerabilities.load_products()
		for name, expected in {
			"7-Zip 22.01 (x64 edition)": "7-Zip",
			"Mozilla Firefox (x64 de)": "Mozilla Firefox",
			"Mozilla Firefox ESR (x64 de)": None,
			"Notepad++ (64-bit x64)": "Notepad++",
			"Microsoft Edge WebView2-Laufzeit": None,
		}.items():
			self.assertEqual(vulnerabilities.match(name, products), expected, name)

	def test_one_ticket_per_customer(self):
		old, fixed = ("7-Zip 22.01 (x64)", "22.01"), ("7-Zip 24.09 (x64)", "24.09")
		text = self.run_check({"V-1": [old, ("Exotisch", "1.0")], "V-2": [old], "V-3": [fixed]})
		self.assertIn("1 neue Tickets", text)
		self.assertEqual(len(self.queries), 2, "Jede Version nur einmal abfragen")
		names = self.open_tickets(self.customer)
		self.assertEqual((len(names), self.open_tickets(self.other)), (1, []))
		issue = frappe.get_doc("Issue", names[0])
		self.assertEqual(issue.sd_internal, 1)
		for part in ("V-1", "V-2", "mindestens 24.09"):
			self.assertIn(part, issue.description)
		version = frappe.get_doc("Servicedesk Software Version", {"product": "7-Zip", "version": "22.01"})
		self.assertEqual(version.device_names, "V-1, V-2")
		frappe.set_user(TECH)
		rows = vulnerabilities.get_devices(version.name)
		self.assertEqual(
			[(r.hostname, r.customer) for r in rows], [("V-1", self.customer), ("V-2", self.customer)]
		)
		frappe.set_user(ANNA)
		self.assertRaises(frappe.PermissionError, vulnerabilities.get_devices, version.name)
		frappe.set_user("Administrator")
		unknown = json.loads(frappe.db.get_single_value("Servicedesk Settings", "vuln_unknown"))
		self.assertEqual(unknown, [["Exotisch", 1]])

		self.run_check({"V-1": [old], "V-2": [fixed]})
		issue.reload()
		self.assertNotIn("V-2", issue.description)
		tickets.set_status(issue.name, "Geschlossen")
		self.run_check({"V-1": [old]})
		self.assertEqual(self.open_tickets(self.customer), [], "Bewusst geschlossen, nicht sofort neu melden")
		self.run_check({"V-1": [old], "V-2": [old]})
		self.assertEqual(len(self.open_tickets(self.customer)), 1, "V-2 ist wieder verwundbar")

	def test_open_form_keeps_results(self):
		stale = frappe.get_doc("Servicedesk Settings")
		frappe.db.set_single_value("Servicedesk Settings", {"rmm_last_result": "neu"}, update_modified=False)
		stale.save()
		self.assertEqual(frappe.db.get_single_value("Servicedesk Settings", "rmm_last_result"), "neu")

	def test_ticket_closes_when_fixed(self):
		self.run_check({"V-3": [("7-Zip 22.01", "22.01")]})
		name = self.open_tickets(self.other)[0]
		self.run_check({"V-3": [("7-Zip 24.09", "24.09")]})
		self.assertEqual(self.status(name)[0], "Geschlossen")

	def test_threshold_and_exploited(self):
		installed = {"V-3": [("7-Zip 24.08", "24.08")]}
		self.run_check(installed)
		self.assertEqual(self.open_tickets(self.other), [])
		self.run_check(installed, exploited=["CVE-2025-0002"])
		self.assertEqual(len(self.open_tickets(self.other)), 1)


class TestKnowledge(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		self.sync_user = make_user("sd-obsidian@example.com", ["Servicedesk Wissen"])
		configure(obsidian_vault="Brain", wissen_portal=1)

	def push(self, *notes):
		frappe.set_user(self.sync_user)
		result = knowledge.push(list(notes))
		frappe.set_user("Administrator")
		return result

	def note(self, title, **values):
		return {
			"path": f"Servicedesk/{title}.md",
			"title": title,
			"tags": [],
			"hash": "h",
			"content": "x",
			**values,
		}

	def test_push_update_and_remove(self):
		self.assertEqual(self.push(self.note("Drucker", content="# Alt"))["saved"], 1)
		self.push(self.note("Drucker", content="# Neu", hash="h2"))
		frappe.set_user(self.sync_user)
		self.assertEqual(knowledge.manifest()["known"]["Servicedesk/Drucker.md"], "h2")
		self.assertEqual(knowledge.remove(["Servicedesk/Drucker.md"]), 1)
		self.assertNotIn("Servicedesk/Drucker.md", knowledge.manifest()["known"])
		issue = frappe.get_doc("Issue", self.ticket())
		frappe.set_user(self.sync_user)
		self.assertFalse(issue.has_permission("read"))

	def test_bad_paths_are_skipped(self):
		for path in ("../x.md", "bild.png", ""):
			self.assertEqual(self.push(self.note("x", path=path))["saved"], 0)

	def test_portal_sees_only_released(self):
		self.push(
			self.note(
				"Passwort ändern",
				portal=True,
				content="Siehe [[Geheime Server]] und [[VPN|Anleitung]]<script>alert(1)</script>",
			),
			self.note("Geheime Server", content="10.0.0.1"),
			self.note("VPN", portal=True),
		)
		frappe.set_user(ANNA)
		titles = [a["title"] for a in knowledge.portal_articles("")]
		self.assertIn("Passwort ändern", titles)
		self.assertNotIn("Geheime Server", titles)
		html = knowledge.portal_article(
			frappe.db.get_value("Servicedesk Article", {"title": "Passwort ändern"})
		)["html"]
		self.assertIn("wissen?artikel=", html)
		self.assertIn("Anleitung</a>", html)
		self.assertNotIn("Geheime Server</a>", html)
		self.assertNotIn("<script", html)
		secret = frappe.db.get_value("Servicedesk Article", {"title": "Geheime Server"})
		self.assertRaises(frappe.PermissionError, knowledge.portal_article, secret)
		self.assertRaises(frappe.PermissionError, knowledge.search, "Server")

	def test_article_from_ticket_and_first_sync(self):
		issue = self.ticket(subject="Scanner offline")
		self.worked(issue, description="Treiber neu installiert")
		frappe.set_user(TECH)
		name = knowledge.create_from_ticket(issue, "Scanner offline")
		doc = frappe.get_doc("Servicedesk Article", name)
		self.assertIn("Treiber neu installiert", doc.content)
		self.assertEqual(doc.portal, 0)
		self.push(self.note("Scanner offline", name=name, path="Servicedesk/Aus Tickets/Scanner offline.md"))
		frappe.set_user(TECH)
		found = knowledge.search("Scanner")[0]
		self.assertEqual(found.name, name)
		self.assertEqual(
			found.obsidian,
			"obsidian://open?vault=Brain&file=Servicedesk%2FAus%20Tickets%2FScanner%20offline.md",
		)
		doc.reload()
		doc.content = "in ERPNext geändert"
		self.assertRaises(frappe.ValidationError, doc.save)


class TestPages(ServicedeskTestCase):
	def test_new_pages_render(self):
		from frappe.utils import set_request
		from frappe.website.serve import get_response

		frappe.local.assets_json = frappe._dict()
		name = self.ticket(issue_type="Change Request")
		frappe.set_user(TECH)
		tickets.request_approval(name, "Umbau <b>groß</b>")
		frappe.set_user(ANNA)
		for path, form, expected in (
			("servicedesk/ticket", {"name": name}, "Bitte um Ihre Freigabe"),
			("servicedesk/wissen", {}, "Hilfe und Anleitungen"),
			("servicedesk", {}, "Wartet auf Kunde"),
		):
			with self.subTest(path=path):
				frappe.local.form_dict = frappe._dict(form)
				set_request(method="GET", path=path)
				response = get_response(path)
				html = response.get_data(as_text=True)
				self.assertEqual(response.status_code, 200, html[-1500:])
				self.assertIn(expected, html)
				self.assertNotIn("<b>groß</b>", html)
