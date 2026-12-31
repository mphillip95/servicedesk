"""Checklisten im Ticket."""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

TEMPLATES = {
	"Neuer Mitarbeiter": [
		"Benutzerkonto und E-Mail-Postfach anlegen",
		"Gruppen, Freigaben und Lizenzen zuweisen",
		"Gerät vorbereiten und inventarisieren",
		"Mehrfaktor-Anmeldung einrichten",
		"Drucker und Telefon einrichten",
		"Zugangsdaten sicher übergeben",
	],
	"Mitarbeiter ausgeschieden": [
		"Konto sperren und aktive Sitzungen beenden",
		"Postfach weiterleiten oder umwandeln",
		"Lizenzen freigeben",
		"Geräte zurücknehmen und löschen",
		"Gemeinsam genutzte Passwörter ändern",
	],
	"PC-Tausch": [
		"Daten und Programme des alten Geräts aufnehmen",
		"Neues Gerät einrichten und aktualisieren",
		"Daten übertragen und mit dem Benutzer prüfen",
		"Überwachung und Datensicherung einrichten",
		"Altgerät löschen und aus der Geräteliste nehmen",
	],
	"Serverwartung": [
		"Datensicherung prüfen und Wiederherstellung testen",
		"Updates einspielen und neu starten",
		"Speicherplatz und Ereignisprotokoll prüfen",
		"Virenschutz und Zertifikate prüfen",
		"Dienste nach dem Neustart testen",
	],
}


def add_templates():
	for title, steps in TEMPLATES.items():
		if not frappe.db.exists("Servicedesk Checklist", title):
			doc = frappe.new_doc("Servicedesk Checklist")
			doc.title = title
			for text in steps:
				doc.append("items", {"text": text})
			doc.insert(ignore_permissions=True)


def fill(issue, checklist: str):
	present = {r.text for r in issue.sd_checklist}
	for item in frappe.get_cached_doc("Servicedesk Checklist", checklist).get("items"):
		if item.text not in present:
			issue.append("sd_checklist", {"text": item.text})


def validate(issue):
	"""Hinterlegt die Checkliste der Ticketart, solange das Ticket noch keine hat."""
	if issue.sd_checklist or not issue.issue_type or not issue.has_value_changed("issue_type"):
		return
	template = frappe.get_cached_value("Issue Type", issue.issue_type, "sd_checklist_template")
	if template:
		fill(issue, template)


@frappe.whitelist(methods=["POST"])
def add(issue: str, checklist: str | None = None, text: str | None = None) -> None:
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	if checklist:
		fill(doc, checklist)
	if (text or "").strip():
		doc.append("sd_checklist", {"text": text.strip()[:300]})
	doc.save()


@frappe.whitelist(methods=["POST"])
def tick(issue: str, row: str, done: int | str) -> dict:
	frappe.get_doc("Issue", issue).check_permission("write")
	if not frappe.db.exists(
		"Servicedesk Checklist Entry", {"name": row, "parent": issue, "parenttype": "Issue"}
	):
		frappe.throw(_("Diesen Schritt gibt es nicht mehr. Bitte neu laden."))
	values = {"done": cint(done), "done_by": None, "done_on": None}
	if cint(done):
		values.update({"done_by": frappe.session.user, "done_on": now_datetime()})
	frappe.db.set_value("Servicedesk Checklist Entry", row, values)
	return values
