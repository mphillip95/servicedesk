import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, nowdate

from servicedesk import recurring


class ServicedeskRecurringTicket(Document):
	def validate(self):
		if self.end_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("Das Enddatum liegt vor dem ersten Ticket."))
		if self.is_new() or self.has_value_changed("start_date") or self.has_value_changed("frequency"):
			# Ein Startdatum von heute zählt noch, frühere Termine werden nicht nachgeholt
			self.next_date = recurring.next_after(self.start_date, self.frequency, add_days(nowdate(), -1))

	@frappe.whitelist()
	def create_now(self) -> str:
		self.check_permission("write")
		name = recurring.create(self)
		self.db_set("last_issue", name)
		return name
