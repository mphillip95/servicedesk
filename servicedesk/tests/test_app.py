import json

import frappe

from servicedesk.api import mobile, pwa, tickets
from servicedesk.tests.test_servicedesk import ANNA, TECH, ServicedeskTestCase
from servicedesk.www.servicedesk import start, technik


class TestApp(ServicedeskTestCase):
	def target(self, page, user):
		frappe.set_user(user)
		with self.assertRaises(frappe.Redirect):
			page.get_context(frappe._dict())
		return frappe.local.flags.redirect_location

	def test_everyone_lands_on_the_right_view(self):
		self.assertEqual(self.target(start, TECH), "/servicedesk/technik")
		self.assertEqual(self.target(start, ANNA), "/servicedesk")
		self.assertEqual(self.target(technik, ANNA), "/servicedesk")
		self.assertTrue(self.target(start, "Guest").startswith("/login?redirect-to="))

	def test_customers_get_no_technician_data(self):
		name = self.ticket()
		frappe.set_user(ANNA)
		for call in (
			lambda: mobile.tickets(),
			lambda: mobile.ticket(name),
			lambda: mobile.options(),
			lambda: mobile.customers("SD"),
			lambda: mobile.note(name, "x"),
			lambda: mobile.create("x"),
		):
			self.assertRaises(frappe.PermissionError, call)

	def test_lists_and_search(self):
		mine, free = self.ticket(subject="Mein Fall"), self.ticket(subject="Freier Fall")
		frappe.set_user(TECH)
		tickets.take(mine)
		names = lambda **kw: [t.name for t in mobile.tickets(**kw)["tickets"]]  # noqa: E731
		self.assertIn(mine, names())
		self.assertNotIn(free, names())
		self.assertIn(free, names(view="frei"))
		self.assertNotIn(mine, names(view="frei"))
		tickets.set_status(mine, "Geschlossen")
		self.assertNotIn(mine, names(view="alle"))
		self.assertIn(mine, names(search="Mein Fall"), "Die Suche findet auch Geschlossenes")

	def test_ticket_with_note_hidden_from_customer(self):
		from servicedesk.api.portal import get_thread

		name = self.ticket()
		frappe.set_user(TECH)
		mobile.note(name, "Passwort <b>vergessen</b>")
		tickets.reply(name, "<p>Wir kommen vorbei</p>", send_email=0)
		data = mobile.ticket(name)
		self.assertEqual([m["kind"] for m in data["messages"]], ["kunde", "intern", "wir"])
		self.assertIn("&lt;b&gt;", data["messages"][1]["content"])
		self.assertEqual(data["contact"]["email"], ANNA)
		frappe.set_user(ANNA)
		self.assertNotIn("vergessen", str(get_thread(frappe.get_doc("Issue", name))))

	def test_create(self):
		frappe.set_user(TECH)
		name = mobile.create("Vor Ort gemeldet", "Monitor defekt", self.customer, "Incident", take=1)
		doc = frappe.get_doc("Issue", name)
		self.assertEqual(
			(doc.customer, doc.sd_responsible, doc.sd_status), (self.customer, TECH, "Zugewiesen")
		)
		self.assertFalse(frappe.db.get_value("Issue", mobile.create("Frei", take=0), "sd_responsible"))
		self.assertRaises(frappe.ValidationError, mobile.create, " ")
		self.assertIn(
			(self.customer, "SD Kunde Eins"),
			[(c.name, c.customer_name) for c in mobile.customers("SD Kunde")],
		)

	def test_worker_and_manifest(self):
		response = pwa.worker()
		self.assertEqual(response.headers["Service-Worker-Allowed"], "/servicedesk")
		self.assertIn("javascript", response.mimetype)
		folder = frappe.get_app_path("servicedesk", "public", "pwa")
		with open(f"{folder}/manifest.webmanifest", encoding="utf-8") as f:
			for icon in json.load(f)["icons"]:
				with open(f"{folder}/{icon['src']}", "rb") as image:
					self.assertEqual(image.read(4), b"\x89PNG")
