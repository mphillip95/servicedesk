app_name = "servicedesk"
app_title = "Servicedesk"
app_publisher = "Servicedesk contributors"
app_description = "Servicedesk für ERPNext: Tickets, Kundenportal, Zeiterfassung und Tactical RMM"
app_email = "noreply@example.com"
app_license = "gpl-3.0"

required_apps = ["frappe/erpnext"]

add_to_apps_screen = [
	{
		"name": "servicedesk",
		"logo": "/assets/servicedesk/images/servicedesk.svg",
		"title": "Servicedesk",
		"route": "/app/servicedesk",
		"has_permission": "servicedesk.utils.has_app_permission",
	}
]

app_include_js = ["/assets/servicedesk/js/timer_bar.js", "/assets/servicedesk/js/updates.js"]
app_include_css = ["/assets/servicedesk/css/desk.css"]

doctype_js = {
	"Issue": "public/js/issue.js",
	"Customer": "public/js/customer.js",
}
doctype_list_js = {"Issue": "public/js/issue_list.js"}

after_install = "servicedesk.install.after_install"
after_migrate = "servicedesk.install.after_migrate"
before_uninstall = "servicedesk.install.before_uninstall"

doc_events = {
	"Issue": {
		"validate": "servicedesk.events.issue.validate",
		"after_insert": "servicedesk.events.issue.after_insert",
		"on_update": "servicedesk.events.issue.on_update",
	},
	"ToDo": {
		"after_insert": "servicedesk.events.issue.todo_created",
		"on_update": "servicedesk.events.issue.todo_updated",
	},
	"Communication": {
		"before_insert": "servicedesk.events.issue.communication_before_insert",
		"on_update": "servicedesk.events.issue.communication_updated",
	},
	"Timesheet": {
		"validate": "servicedesk.timesheet.validate_timesheet",
		"on_update": "servicedesk.timesheet.pull_from_timesheet",
		"on_update_after_submit": "servicedesk.timesheet.pull_from_timesheet",
		"on_cancel": "servicedesk.timesheet.release_entries",
		"on_discard": "servicedesk.timesheet.release_entries",
		"on_trash": "servicedesk.timesheet.release_entries",
	},
}

ignore_links_on_delete = [
	"Ticket Time Entry",
	"Servicedesk RMM Alert",
	"Servicedesk Device Software",
	"Servicedesk Software Version",
	"Servicedesk Expiry",
	"Servicedesk Update",
]

scheduler_events = {
	"cron": {
		"*/15 * * * *": [
			"servicedesk.integrations.tactical_rmm.scheduled_sync",
			"servicedesk.appointments.scheduled_pull",
		],
		"*/5 * * * *": [
			"servicedesk.integrations.rmm_alerts.scheduled",
			"servicedesk.integrations.updates.scheduled",
		],
		"20 1 * * *": ["servicedesk.integrations.vulnerabilities.scheduled"],
		"0 5 * * *": ["servicedesk.recurring.create_due"],
		"30 5 * * *": ["servicedesk.expiry.run"],
		"0 6 * * *": ["servicedesk.reports.run"],
		"0 9 * * *": ["servicedesk.followup.run"],
	},
	"hourly": ["servicedesk.api.timer.warn_long_running"],
}

# Ein Portal statt zweier: die einfache Ticketliste von ERPNext führt hierher.
website_redirects = [
	{"source": "/issues", "target": "/servicedesk", "redirect_http_status": 302},
	{"source": r"/issues/(.+)", "target": r"/servicedesk/ticket?name=\1", "redirect_http_status": 302},
]

standard_portal_menu_items = [
	{"title": "Servicedesk", "route": "/servicedesk", "reference_doctype": "", "role": "Customer"},
]

before_tests = "servicedesk.tests.setup.before_tests"
