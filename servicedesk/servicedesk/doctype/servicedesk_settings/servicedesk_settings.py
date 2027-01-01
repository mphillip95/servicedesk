from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_time, now_datetime
from frappe.utils.scheduler import is_scheduler_disabled

# Schreiben die Hintergrundjobs. Ein länger geöffnetes Formular brächte beim Speichern alte Werte zurück
RESULTS = ("rmm_last_sync", "rmm_last_result", "vuln_last_run", "vuln_last_result", "vuln_unknown")


class ServicedeskSettings(Document):
	def validate(self):
		before = self.get_doc_before_save()
		for field in RESULTS if before else ():
			self.set(field, before.get(field))
		for field in ("rmm_api_url", "rmm_web_url"):
			value = (self.get(field) or "").strip().rstrip("/")
			if value:
				url = urlparse(value)
				if url.scheme != "https" or not url.hostname:
					frappe.throw(
						_(
							"{0} muss mit https:// beginnen, sonst ginge der API-Schlüssel unverschlüsselt übers Netz."
						).format(self.meta.get_label(field))
					)
			self.set(field, value)
		if self.patch_enabled and not self.rmm_enabled:
			frappe.throw(_("Updates lassen sich nur verteilen, wenn Tactical RMM verbunden ist."))
		if self.booking_enabled and not self.m365_enabled:
			frappe.throw(
				_("Kunden können nur buchen, wenn der Kalender verbunden ist. Sonst gäbe es Doppelbuchungen.")
			)
		for row in self.booking_hours:
			if get_time(row.from_time) >= get_time(row.to_time):
				frappe.throw(_("Buchbare Zeiten, Zeile {0}: „Von“ muss vor „Bis“ liegen.").format(row.idx))
		if self.close_days and self.close_days <= cint(self.remind_days):
			frappe.throw(_("Geschlossen werden kann erst nach der Erinnerung."))
		if self.rmm_alerts and not (self.get_doc_before_save() or frappe._dict()).get("rmm_alerts"):
			# Sonst entstünde für jeden alten Alarm auf einen Schlag ein Ticket
			self.rmm_alerts_since = now_datetime()

	@frappe.whitelist()
	def check_mail(self) -> list[str]:
		"""Prüft, ob Kundenantworten per E-Mail im Ticket ankommen können. Ändert nichts."""
		frappe.only_for("System Manager")
		if not self.email_account:
			return ["Es ist kein Support-Postfach ausgewählt."]
		account = frappe.get_doc("Email Account", self.email_account)
		problems = []
		if not account.enable_outgoing:
			problems.append("Im Postfach ist „Ausgehend aktivieren“ nicht gesetzt, es kann nichts versenden.")
		if not account.enable_incoming:
			problems.append(
				"Im Postfach ist „Eingehend aktivieren“ nicht gesetzt, Antworten kommen nicht an."
			)
		elif "Issue" not in [account.append_to, *[f.append_to for f in account.imap_folder]]:
			problems.append(
				"Das Postfach legt keine Tickets an. Beim IMAP-Ordner „Posteingang“ (oder bei POP im Feld "
				"„Anhängen an“) muss Issue stehen. Achtung: Danach wird jede neue E-Mail in diesem Postfach "
				"zu einem Ticket, also kein persönliches Postfach verwenden."
			)
		if not frappe.db.exists("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}):
			problems.append(
				"In ERPNext fehlt ein Standard-Ausgangskonto. Ohne dieses scheitern Kopien eingehender "
				"E-Mails an den Verantwortlichen. Beim Support-Postfach „Standard ausgehend“ setzen genügt."
			)
		if is_scheduler_disabled(verbose=False):
			problems.append(
				"Der Zeitplaner von ERPNext ist aus, E-Mails werden weder abgeholt noch versendet."
			)
		return problems

	@frappe.whitelist()
	def check_software(self) -> None:
		frappe.only_for("System Manager")
		from servicedesk.integrations.vulnerabilities import enqueue

		if not self.rmm_enabled:
			frappe.throw(
				_("Die Softwarelisten kommen aus Tactical RMM. Bitte zuerst dort die Verbindung einrichten.")
			)
		enqueue()

	@frappe.whitelist()
	def sync_now(self) -> str:
		frappe.only_for("System Manager")
		from servicedesk.integrations.tactical_rmm import sync

		return sync()
