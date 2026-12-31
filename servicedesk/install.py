import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission
from frappe.utils import now_datetime

from servicedesk.checklists import add_templates
from servicedesk.integrations.vulnerabilities import add_products

CUSTOM_FIELDS = {
	"Issue": [
		{
			"fieldname": "sd_status",
			"label": "Bearbeitungsstatus",
			"fieldtype": "Select",
			"options": "Neu\nZugewiesen\nIn Bearbeitung\nWartet auf Kunde\nGeschlossen",
			"default": "Neu",
			"insert_after": "status",
			"in_standard_filter": 1,
			"search_index": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "sd_responsible",
			"label": "Verantwortlich",
			"fieldtype": "Link",
			"options": "User",
			"insert_after": "issue_type",
			"in_list_view": 1,
			"in_standard_filter": 1,
			"search_index": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "sd_device",
			"label": "Gerät",
			"fieldtype": "Link",
			"options": "Servicedesk Device",
			"insert_after": "sd_responsible",
			"in_standard_filter": 1,
		},
		{
			"fieldname": "sd_closed_on",
			"label": "Geschlossen am",
			"fieldtype": "Datetime",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_device",
			"depends_on": "sd_closed_on",
		},
		{
			"fieldname": "sd_parent",
			"label": "Gehört zu Ticket",
			"fieldtype": "Link",
			"options": "Issue",
			"insert_after": "sd_closed_on",
			"search_index": 1,
			"no_copy": 1,
			"description": "Hauptticket, z. B. ein Major Incident",
		},
		{
			"fieldname": "sd_internal",
			"label": "Im Kundenportal verbergen",
			"fieldtype": "Check",
			"default": "0",
			"insert_after": "sd_parent",
			"description": "Der Kunde sieht das Ticket nicht und bekommt keine E-Mails dazu",
		},
		{
			"fieldname": "sd_source",
			"label": "Automatisch angelegt durch",
			"fieldtype": "Data",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_internal",
			"depends_on": "sd_source",
			"in_standard_filter": 1,
		},
		{
			"fieldname": "sd_findings",
			"label": "Funde",
			"fieldtype": "Long Text",
			"hidden": 1,
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_source",
		},
		{
			"fieldname": "sd_waiting_since",
			"label": "Wartet auf Kunde seit",
			"fieldtype": "Datetime",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_findings",
			"depends_on": "sd_waiting_since",
		},
		{
			"fieldname": "sd_reminded_on",
			"label": "Kunde erinnert am",
			"fieldtype": "Datetime",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_waiting_since",
			"depends_on": "sd_reminded_on",
		},
		{
			"fieldname": "sd_merged_into",
			"label": "Zusammengeführt mit",
			"fieldtype": "Link",
			"options": "Issue",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_reminded_on",
			"depends_on": "sd_merged_into",
		},
		{
			"fieldname": "sd_booking",
			"label": "Kunde darf einen Vor-Ort-Termin buchen",
			"fieldtype": "Check",
			"default": "0",
			"no_copy": 1,
			"insert_after": "sd_merged_into",
			"description": "Nur nötig, wenn die Einstellungen die Buchung auf freigegebene Tickets beschränken",
		},
		{
			"fieldname": "sd_checklist_section",
			"label": "Checkliste",
			"fieldtype": "Section Break",
			"insert_after": "sd_approval_note",
			"depends_on": "eval:!doc.__islocal && (doc.sd_checklist || []).length",
		},
		{"fieldname": "sd_checklist_html", "fieldtype": "HTML", "insert_after": "sd_checklist_section"},
		{
			"fieldname": "sd_checklist",
			"label": "Checkliste",
			"fieldtype": "Table",
			"options": "Servicedesk Checklist Entry",
			"hidden": 1,
			"no_copy": 1,
			"insert_after": "sd_checklist_html",
		},
		{
			"fieldname": "sd_approval_section",
			"label": "Freigabe",
			"fieldtype": "Section Break",
			"insert_after": "description",
			"depends_on": "sd_approval",
		},
		{
			"fieldname": "sd_approval",
			"label": "Freigabe",
			"fieldtype": "Select",
			"options": "\nAusstehend\nFreigegeben\nAbgelehnt",
			"read_only": 1,
			"no_copy": 1,
			"in_standard_filter": 1,
			"insert_after": "sd_approval_section",
		},
		{
			"fieldname": "sd_approval_text",
			"label": "Was freigegeben werden soll",
			"fieldtype": "Small Text",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_approval",
		},
		{
			"fieldname": "sd_approval_requested",
			"label": "Kunde wurde gefragt",
			"fieldtype": "Check",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_approval_text",
		},
		{"fieldname": "sd_approval_cb", "fieldtype": "Column Break", "insert_after": "sd_approval_requested"},
		{
			"fieldname": "sd_approval_by",
			"label": "Entschieden von",
			"fieldtype": "Data",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_approval_cb",
		},
		{
			"fieldname": "sd_approval_on",
			"label": "Entschieden am",
			"fieldtype": "Datetime",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_approval_by",
		},
		{
			"fieldname": "sd_approval_note",
			"label": "Anmerkung",
			"fieldtype": "Small Text",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_approval_on",
		},
		{
			"fieldname": "sd_time_section",
			"label": "Zeiterfassung",
			"fieldtype": "Section Break",
			"insert_after": "sd_checklist",
			"depends_on": "eval:!doc.__islocal",
		},
		{"fieldname": "sd_time_html", "fieldtype": "HTML", "insert_after": "sd_time_section"},
		{"fieldname": "sd_time_totals", "fieldtype": "Section Break", "insert_after": "sd_time_html"},
		{
			"fieldname": "sd_total_hours",
			"label": "Stunden gesamt",
			"fieldtype": "Float",
			"precision": "2",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_time_totals",
		},
		{"fieldname": "sd_time_cb", "fieldtype": "Column Break", "insert_after": "sd_total_hours"},
		{
			"fieldname": "sd_billable_hours",
			"label": "Verrechenbare Stunden",
			"fieldtype": "Float",
			"precision": "2",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_time_cb",
		},
	],
	"Issue Type": [
		{
			"fieldname": "sd_portal",
			"label": "Im Kundenportal wählbar",
			"fieldtype": "Check",
			"default": "0",
			"insert_after": "description",
		},
		{
			"fieldname": "sd_needs_approval",
			"label": "Braucht eine Freigabe, bevor gearbeitet wird",
			"fieldtype": "Check",
			"default": "0",
			"insert_after": "sd_portal",
		},
		{
			"fieldname": "sd_checklist_template",
			"label": "Checkliste automatisch einfügen",
			"fieldtype": "Link",
			"options": "Servicedesk Checklist",
			"insert_after": "sd_needs_approval",
		},
	],
	"Customer": [
		{
			"fieldname": "sd_report_section",
			"label": "Servicedesk",
			"fieldtype": "Section Break",
			"insert_after": "portal_users",
		},
		{
			"fieldname": "sd_report_monthly",
			"label": "Monatlichen Servicebericht senden",
			"fieldtype": "Check",
			"default": "0",
			"insert_after": "sd_report_section",
			"description": "Ob sofort oder erst nach Freigabe, steht in den Servicedesk-Einstellungen",
		},
		{
			"fieldname": "sd_report_email",
			"label": "Bericht an",
			"fieldtype": "Data",
			"options": "Email",
			"insert_after": "sd_report_monthly",
			"depends_on": "sd_report_monthly",
			"description": "Leer = Haupt-E-Mail des Kunden",
		},
	],
	"Sales Invoice Item": [
		{
			"fieldname": "sd_contract",
			"label": "Wartungsvertrag",
			"fieldtype": "Link",
			"options": "Servicedesk Contract",
			"hidden": 1,
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"insert_after": "description",
		},
		{
			"fieldname": "sd_period",
			"label": "Vertragszeitraum ab",
			"fieldtype": "Date",
			"hidden": 1,
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"insert_after": "sd_contract",
		},
		{
			"fieldname": "sd_material",
			"label": "Material aus Einsatz",
			"fieldtype": "Data",
			"hidden": 1,
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"insert_after": "sd_period",
		},
	],
	"Timesheet": [
		{
			"fieldname": "sd_auto",
			"label": "Vom Servicedesk angelegt",
			"fieldtype": "Check",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "parent_project",
		}
	],
	"Timesheet Detail": [
		{
			"fieldname": "sd_issue",
			"label": "Ticket",
			"fieldtype": "Link",
			"options": "Issue",
			"read_only": 1,
			"in_list_view": 0,
			"insert_after": "task",
		},
		{
			"fieldname": "sd_time_entry",
			"label": "Ticket-Zeiteintrag",
			"fieldtype": "Data",
			"hidden": 1,
			"read_only": 1,
			"print_hide": 1,
			"insert_after": "sd_issue",
		},
	],
}

# Art -> darf der Kunde sie im Portal selbst wählen?
ISSUE_TYPES = {
	"Incident": 1,
	"Major Incident": 0,
	"Service Request": 1,
	"Change Request": 1,
	"Task": 0,
	"Ticket": 1,
}


def after_install():
	make_custom_fields()
	for name, portal in ISSUE_TYPES.items():
		if not frappe.db.exists("Issue Type", name):
			doc = frappe.new_doc("Issue Type")
			doc.name = name
			doc.sd_portal = portal
			doc.sd_needs_approval = int(name == "Change Request")
			doc.insert(ignore_permissions=True, set_name=name)
	# Der ERPNext-Status (Open/Closed) läuft im Hintergrund mit, bedient wird nur sd_status
	make_property_setter("Issue", "status", "hidden", 1, "Check", validate_fields_for_doctype=False)
	make_property_setter("Issue", "status", "in_list_view", 0, "Check", validate_fields_for_doctype=False)
	make_property_setter(
		"Issue", "status", "in_standard_filter", 0, "Check", validate_fields_for_doctype=False
	)
	# ERPNext liest die Support-Einstellungen bei jedem Ticket, gibt dem Support Team aber kein Recht darauf
	add_permission("Support Settings", "Support Team")
	adopt_existing_issues()
	add_text_blocks()
	add_products()
	add_templates()

	doc = frappe.get_doc("Servicedesk Settings")
	for df in doc.meta.fields:
		if df.default and doc.get(df.fieldname) in (None, "", 0):
			doc.set(df.fieldname, df.default)
	if not doc.booking_hours:
		for weekday in ("Montag", "Dienstag", "Mittwoch"):
			for start, end in (("09:00:00", "12:00:00"), ("13:00:00", "17:00:00")):
				doc.append("booking_hours", {"weekday": weekday, "from_time": start, "to_time": end})
	doc.flags.ignore_permissions = True
	doc.save()


def adopt_existing_issues():
	issue = frappe.qb.DocType("Issue")
	for closed, state in ((True, "Geschlossen"), (False, "Neu")):
		done = issue.status.isin(["Resolved", "Closed"])
		frappe.qb.update(issue).set(issue.sd_status, state).where(done if closed else done.negate()).run()
	frappe.qb.update(issue).set(issue.sd_status, "Wartet auf Kunde").set(
		issue.sd_waiting_since, now_datetime()
	).where(issue.status == "On Hold").run()


TEXT_BLOCKS = {
	"Rückfrage": "<p>Guten Tag {ansprechpartner},</p><p>damit wir weiterkommen, brauchen wir noch folgende Angaben:</p><p></p><p>Freundliche Grüße<br>{techniker}</p>",
	"Fernwartung vereinbaren": "<p>Guten Tag {ansprechpartner},</p><p>wir möchten uns das per Fernwartung ansehen. Wann passt es Ihnen, und unter welcher Nummer erreichen wir Sie?</p><p>Freundliche Grüße<br>{techniker}</p>",
	"Erledigt": "<p>Guten Tag {ansprechpartner},</p><p>das Problem ist behoben. Falls es noch einmal auftritt, antworten Sie einfach auf diese Nachricht.</p><p>Freundliche Grüße<br>{techniker}</p>",
}


def add_text_blocks():
	for title, content in TEXT_BLOCKS.items():
		if not frappe.db.exists("Servicedesk Text Block", title):
			doc = frappe.new_doc("Servicedesk Text Block")
			doc.update({"title": title, "content": content})
			doc.insert(ignore_permissions=True)


def after_migrate():
	make_custom_fields()


def make_custom_fields():
	fields = {
		dt: [{**df, "module": "Servicedesk"} for df in dt_fields] for dt, dt_fields in CUSTOM_FIELDS.items()
	}
	create_custom_fields(fields, ignore_validate=True)


def before_uninstall():
	frappe.db.delete("Custom DocPerm", {"parent": "Support Settings", "role": "Support Team"})
	for prop in ("hidden", "in_list_view", "in_standard_filter"):
		frappe.db.delete("Property Setter", {"doc_type": "Issue", "field_name": "status", "property": prop})
	for dt, fields in CUSTOM_FIELDS.items():
		for df in fields:
			name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": df["fieldname"]})
			if name:
				frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
