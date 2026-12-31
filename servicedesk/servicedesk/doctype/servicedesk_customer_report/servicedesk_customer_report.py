import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, formatdate, get_datetime, getdate, now_datetime
from frappe.utils.html_utils import sanitize_html

from servicedesk import contracts
from servicedesk.events.issue import CLOSED
from servicedesk.utils import send_mail


class ServicedeskCustomerReport(Document):
	def validate(self):
		if getdate(self.from_date) > getdate(self.to_date):
			frappe.throw(_("„Von“ muss vor „Bis“ liegen."))

	@frappe.whitelist()
	def get_preview(self) -> str:
		self.check_permission("read")
		template = frappe.db.get_value("Print Format", "Servicedesk Kundenauswertung", "html")
		return frappe.render_template(template, {"doc": self})

	@frappe.whitelist()
	def send_to_customer(self) -> None:
		self.check_permission("write")
		self.deliver()

	def deliver(self):
		if not self.send_to:
			frappe.throw(_("Bitte eine Empfängeradresse eintragen."))
		pdf = frappe.attach_print(
			self.doctype,
			self.name,
			file_name=f"Servicebericht {self.from_date} bis {self.to_date}",
			print_format="Servicedesk Kundenauswertung",
			lang="de",
		)
		span = f"{formatdate(self.from_date, 'dd.MM.yyyy')} bis {formatdate(self.to_date, 'dd.MM.yyyy')}"
		error = send_mail(
			self.send_to,
			f"Servicebericht {span}",
			f"<p>Guten Tag,</p><p>anbei erhalten Sie den Servicebericht für den Zeitraum {span}.</p>",
			# Ohne Bezug zum Bericht wird eine Antwort des Kunden zu einem neuen Ticket und geht nicht unter
			None,
			attachments=[pdf],
		)
		if error:
			frappe.throw(_("Der Bericht ging nicht hinaus: {0}").format(error))
		self.db_set("sent_on", now_datetime())

	def get_report(self) -> dict:
		"""Alle Tickets, die im Zeitraum gemeldet wurden oder an denen im Zeitraum gearbeitet wurde."""
		start = get_datetime(self.from_date)
		end = get_datetime(add_days(self.to_date, 1))
		tickets = self.get_tickets(start, end)
		entries = self.get_entries([t.name for t in tickets], start, end)

		types, total = (
			{},
			frappe._dict(label="Gesamt", count=0, open=0, hours=0.0, contract_hours=0.0, billing_hours=0.0),
		)
		for ticket in tickets:
			ticket.entries = entries.get(ticket.name, [])
			ticket.hours = sum(flt(e.hours) for e in ticket.entries)
			ticket.billing_hours = sum(flt(e.billing_hours) for e in ticket.entries)
			ticket.contract_hours = sum(flt(e.contract_hours) for e in ticket.entries)
			label = ticket.issue_type or "Ohne Art"
			group = types.setdefault(
				label,
				frappe._dict(label=label, count=0, open=0, hours=0.0, contract_hours=0.0, billing_hours=0.0),
			)
			for row in (group, total):
				row.count += 1
				row.open += ticket.sd_status != CLOSED
				row.hours += ticket.hours
				row.billing_hours += ticket.billing_hours
				row.contract_hours += ticket.contract_hours
		return frappe._dict(
			tickets=tickets,
			types=sorted(types.values(), key=lambda t: (-t.count, t.label)),
			total=total,
			contracts=self.get_contracts(),
		)

	def get_contracts(self) -> list:
		"""Kontingentstand je Vertragszeitraum, der in den Berichtszeitraum fällt."""
		rows = []
		for name in frappe.get_all(
			"Servicedesk Contract", {"customer": self.customer}, pluck="name", order_by="start_date asc"
		):
			contract = frappe.get_cached_doc("Servicedesk Contract", name)
			last = min(getdate(self.to_date), getdate(contract.end_date or self.to_date))
			day = max(getdate(self.from_date), getdate(contract.start_date))
			while day <= last:
				state = contracts.status(contract, day)
				if contract.active or state.used:
					rows.append(state)
				if not state.end:
					break
				day = getdate(add_days(state.end, 1))
		return rows

	def get_tickets(self, start, end) -> list:
		filters = {"customer": self.customer}
		if self.company:
			filters["company"] = self.company
		if self.issue_types:
			filters["issue_type"] = ["in", [t.issue_type for t in self.issue_types]]
		if not self.include_internal:
			filters["sd_internal"] = 0
		if self.only_open:
			filters["sd_status"] = ["!=", CLOSED]
		worked_on = frappe.get_all(
			"Ticket Time Entry",
			filters=[["from_time", ">=", start], ["from_time", "<", end], ["to_time", "is", "set"]],
			pluck="issue",
			distinct=True,
		)
		tickets = frappe.get_all(
			"Issue",
			filters=filters,
			or_filters=[
				["opening_date", "between", [getdate(self.from_date), getdate(self.to_date)]],
				["name", "in", worked_on or [""]],
			],
			fields=[
				"name",
				"subject",
				"issue_type",
				"priority",
				"status",
				"sd_status",
				"sd_responsible",
				"sd_device",
				"opening_date",
				"opening_time",
				"sd_closed_on",
				"description",
				"resolution_details",
			],
			order_by="opening_date asc, name asc",
			limit_page_length=0,
		)
		for t in tickets:
			t.status_label = t.sd_status
			t.opened = get_datetime(f"{t.opening_date} {t.opening_time or '00:00:00'}")
			t.resolved = t.sd_closed_on if t.sd_status == CLOSED else None
			t.responsible_name = frappe.utils.get_fullname(t.sd_responsible) if t.sd_responsible else None
			t.device_name = t.sd_device and frappe.db.get_value("Servicedesk Device", t.sd_device, "hostname")
			t.description = sanitize_html(t.description or "", always_sanitize=True)
			t.resolution = sanitize_html(t.resolution_details or "", always_sanitize=True)
		return tickets

	def get_entries(self, issues: list, start, end) -> dict:
		result = {}
		if not issues:
			return result
		for row in frappe.get_all(
			"Ticket Time Entry",
			filters=[
				["issue", "in", issues],
				["from_time", ">=", start],
				["from_time", "<", end],
				["to_time", "is", "set"],
			],
			fields=[
				"issue",
				"user",
				"from_time",
				"to_time",
				"hours",
				"billing_hours",
				"contract_hours",
				"description",
				"activity_type",
			],
			order_by="from_time asc",
			limit_page_length=0,
		):
			row.user_name = frappe.utils.get_fullname(row.user)
			result.setdefault(row.issue, []).append(row)
		return result
