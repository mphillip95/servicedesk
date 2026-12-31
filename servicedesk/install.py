import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

CUSTOM_FIELDS = {
	"Issue": [
		{
			"fieldname": "sd_status",
			"label": "Bearbeitungsstatus",
			"fieldtype": "Select",
			"options": "Neu\nZugewiesen\nIn Bearbeitung\nGeschlossen",
			"default": "Neu",
			"insert_after": "status",
			"in_list_view": 1,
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
			"fieldname": "sd_time_section",
			"label": "Zeiterfassung",
			"fieldtype": "Section Break",
			"insert_after": "description",
			"depends_on": "eval:!doc.__islocal",
		},
		{"fieldname": "sd_time_html", "fieldtype": "HTML", "insert_after": "sd_time_section"},
		{
			"fieldname": "sd_total_hours",
			"label": "Stunden gesamt",
			"fieldtype": "Float",
			"precision": "2",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "sd_time_html",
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
		}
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
			doc.insert(ignore_permissions=True, set_name=name)
	# Der ERPNext-Status (Open/Closed) läuft im Hintergrund mit, bedient wird nur sd_status
	make_property_setter("Issue", "status", "hidden", 1, "Check", validate_fields_for_doctype=False)
	make_property_setter("Issue", "status", "in_list_view", 0, "Check", validate_fields_for_doctype=False)
	adopt_existing_issues()

	doc = frappe.get_doc("Servicedesk Settings")
	for df in doc.meta.fields:
		if df.default and doc.get(df.fieldname) in (None, "", 0):
			doc.set(df.fieldname, df.default)
	doc.flags.ignore_permissions = True
	doc.save()


def adopt_existing_issues():
	issue = frappe.qb.DocType("Issue")
	for closed, state in ((True, "Geschlossen"), (False, "Neu")):
		done = issue.status.isin(["Resolved", "Closed"])
		frappe.qb.update(issue).set(issue.sd_status, state).where(done if closed else done.negate()).run()


def after_migrate():
	make_custom_fields()


def make_custom_fields():
	fields = {
		dt: [{**df, "module": "Servicedesk"} for df in dt_fields] for dt, dt_fields in CUSTOM_FIELDS.items()
	}
	create_custom_fields(fields, ignore_validate=True)


def before_uninstall():
	for prop in ("hidden", "in_list_view"):
		frappe.db.delete("Property Setter", {"doc_type": "Issue", "field_name": "status", "property": prop})
	for dt, fields in CUSTOM_FIELDS.items():
		for df in fields:
			name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": df["fieldname"]})
			if name:
				frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
