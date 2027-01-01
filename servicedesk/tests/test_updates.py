from unittest.mock import patch

import frappe
import requests
from frappe.utils import add_to_date, now_datetime

from servicedesk.integrations import updates, vulnerabilities
from servicedesk.integrations.tactical_rmm import AgentUnreachable
from servicedesk.tests.setup import make_user
from servicedesk.tests.test_extensions import configure
from servicedesk.tests.test_servicedesk import TECH, ServicedeskTestCase

PATCHER = "sd-updates@example.com"


class Rmm:
	"""Nachgebautes Tactical RMM mit Softwarelisten und Aufträgen."""

	def __init__(self):
		self.software, self.actions, self.orders = {}, {}, []
		self.offline, self.lost = set(), False

	def __call__(self, path, method="GET", body=None, key_field="rmm_api_key", raw=False):
		assert key_field == "patch_api_key", "Updates brauchen den eigenen Schlüssel"
		agent = path.strip("/").split("/")[1]
		if path.endswith("/pendingactions/"):
			return list(self.actions.get(agent, []))
		if method == "GET":
			return {"software": [{"name": n, "version": v} for n, v in self.software[agent]]}
		if agent in self.offline:
			raise AgentUnreachable("weg")
		if method == "POST":
			self.orders.append((agent, body["name"]))
			entry = {"id": 100 + len(self.orders), "action_type": "chocoinstall", "status": "pending"}
			self.actions.setdefault(agent, []).append({**entry, "details": {"name": body["name"]}})
			if self.lost:
				raise requests.ConnectionError
		return "ok"

	def finish(self, agent, version=None, installed=True):
		action = self.actions[agent][-1]
		action.update(status="completed")
		action["details"].update(installed=installed, output="Chocolatey v2")
		if version:
			self.software[agent] = [(f"7-Zip {version} (x64)", version)]


class TestUpdates(ServicedeskTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Servicedesk Update")
		make_user(PATCHER, ["Support Team", "Servicedesk Updates"])
		configure(
			rmm_enabled=1,
			rmm_api_url="https://rmm.example.com",
			rmm_api_key="lesen",
			patch_enabled=1,
			patch_api_key="schreiben",
			vuln_min_score=7,
		)
		self.rmm, self.devices = Rmm(), {}
		patcher = patch("servicedesk.integrations.updates.fetch", side_effect=self.rmm)
		patcher.start()
		self.addCleanup(patcher.stop)
		for host, customer in (("U-1", self.customer), ("U-2", self.customer), ("U-3", self.other)):
			doc = frappe.new_doc("Servicedesk Device")
			doc.update({"hostname": host, "agent_id": f"agent-{host}", "customer": customer})
			doc.insert()
			self.devices[host] = doc.name
			self.rmm.software[f"agent-{host}"] = [("7-Zip 22.01 (x64)", "22.01")]
			vulnerabilities.save_software(
				doc,
				[{"name": "7-Zip 22.01 (x64)", "version": "22.01"}],
				vulnerabilities.load_products(),
				vulnerabilities.Counter(),
			)
		self.version = frappe.db.get_value(
			"Servicedesk Software Version", {"product": "7-Zip", "version": "22.01"}
		)
		frappe.db.set_value(
			"Servicedesk Software Version",
			self.version,
			{"cve_count": 1, "max_score": 8, "fixed_in": "24.09"},
		)

	def start(self, *hosts, product="7-Zip", **kwargs):
		frappe.set_user(PATCHER)
		try:
			return updates.start([{"device": self.devices[h], "product": product} for h in hosts], **kwargs)
		finally:
			frappe.set_user("Administrator")

	def state(self, host):
		return frappe.get_last_doc("Servicedesk Update", {"hostname": host})

	def test_success_is_verified_and_noted(self):
		vulnerabilities.update_tickets()
		ticket = frappe.db.get_value("Issue", {"sd_source": "Schwachstellen", "customer": self.customer})
		frappe.set_user(PATCHER)
		rows = updates.get_candidates(issue=ticket)
		self.assertEqual([(r["hostname"], r["package"]) for r in rows], [("U-1", "7zip"), ("U-2", "7zip")])
		self.assertEqual(self.start("U-1", issue=ticket), 1)
		self.assertEqual(self.start("U-1", issue=ticket), 0, "Läuft schon")
		updates.process()
		updates.process()
		self.assertEqual(self.rmm.orders, [("agent-U-1", "7zip")], "Genau ein Auftrag")
		self.assertEqual(self.state("U-1").status, "Läuft")
		self.rmm.finish("agent-U-1", "26.06")
		updates.process()
		doc = self.state("U-1")
		self.assertEqual((doc.status, doc.from_version, doc.to_version), ("Aktualisiert", "22.01", "26.06"))
		self.assertEqual((doc.issue, doc.started_by), (ticket, PATCHER))
		notes = str(frappe.get_all("Comment", {"reference_name": ticket}, pluck="content"))
		self.assertIn("22.01 → 26.06", notes)
		self.assertEqual(
			frappe.db.get_value("Servicedesk Software Version", self.version, "device_names"), "U-2, U-3"
		)

	def test_results_that_are_no_success(self):
		self.start("U-1", "U-2", "U-3")
		updates.process()
		self.rmm.finish("agent-U-1", installed=True)
		self.rmm.finish("agent-U-2", installed=False)
		updates.process()
		self.assertEqual(
			self.state("U-1").status, "Nicht aktualisiert", "Erfolg gemeldet, alte Version noch da"
		)
		self.assertEqual(self.state("U-2").status, "Fehlgeschlagen")
		self.state("U-3").db_set("started_on", add_to_date(now_datetime(), hours=-2))
		updates.process()
		self.assertEqual(self.state("U-3").status, "Unklar")

	def test_offline_waits_and_lost_answer_is_not_repeated(self):
		self.rmm.offline.add("agent-U-1")
		self.start("U-1")
		updates.process()
		self.assertEqual((self.state("U-1").status, self.rmm.orders), ("Wartet", []))
		self.rmm.offline.clear()
		self.rmm.lost = True
		updates.process()
		updates.process()
		self.assertEqual((self.state("U-1").status, len(self.rmm.orders)), ("Läuft", 1))
		self.rmm.finish("agent-U-1", "26.06")
		updates.process()
		self.assertEqual(self.state("U-1").status, "Aktualisiert")

	def test_old_action_is_not_taken_for_result(self):
		self.start("U-1")
		updates.process()
		self.rmm.finish("agent-U-1", installed=False)
		updates.process()
		self.start("U-1")
		updates.process()
		updates.process()
		self.assertEqual(self.state("U-1").status, "Läuft")
		self.assertEqual(len(self.rmm.orders), 2)

	def test_one_at_a_time_per_device_later_and_cancel(self):
		device = frappe.get_doc("Servicedesk Device", self.devices["U-1"])
		both = [
			{"name": "7-Zip 22.01 (x64)", "version": "22.01"},
			{"name": "VLC media player", "version": "3.0.12"},
		]
		vulnerabilities.save_software(
			device, both, vulnerabilities.load_products(), vulnerabilities.Counter()
		)
		self.start("U-1")
		self.start("U-1", product="VLC media player")
		updates.process()
		self.assertEqual(len(self.rmm.orders), 1)
		self.start("U-2", start_after=str(add_to_date(now_datetime(), hours=3)))
		updates.process()
		doc = self.state("U-2")
		self.assertEqual((doc.status, len(self.rmm.orders)), ("Wartet", 1))
		frappe.set_user(PATCHER)
		updates.cancel(doc.name)
		running = frappe.db.get_value("Servicedesk Update", {"status": "Läuft"})
		self.assertRaises(frappe.ValidationError, updates.cancel, running)
		frappe.set_user("Administrator")
		self.assertEqual(self.state("U-2").status, "Abgebrochen")

	def test_who_and_what(self):
		item = [{"device": self.devices["U-1"], "product": "7-Zip", "package": "evil"}]
		frappe.set_user(TECH)
		self.assertRaises(frappe.PermissionError, updates.start, item)
		self.assertRaises(frappe.PermissionError, updates.get_candidates, self.version)
		self.start("U-1")
		self.assertEqual(self.state("U-1").package, "7zip", "Das Paket bestimmt nie der Aufrufer")
		self.assertRaises(frappe.ValidationError, self.start, "U-1", product="TeamViewer")
		self.assertRaises(frappe.ValidationError, self.start, "U-1", product="GIMP")
		for bad in ("--source=x", "a b", "a;b", ""):
			self.assertFalse(updates.is_package(bad), bad)
		configure(patch_enabled=0)
		self.assertRaises(frappe.ValidationError, self.start, "U-2")
		updates.process()
		self.assertEqual(self.rmm.orders, [], "Ausgeschaltet startet auch Wartendes nicht")
