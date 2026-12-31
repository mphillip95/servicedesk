import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, nowdate

from servicedesk import contracts


class ServicedeskContract(Document):
	def validate(self):
		if self.end_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("Das Ende liegt vor dem Beginn."))
		if self.active:
			self.check_overlap()

	def check_overlap(self):
		"""Zwei Verträge für dieselben Tickets im selben Zeitraum wären nicht eindeutig."""
		mine = {t.issue_type for t in self.issue_types}
		for name in frappe.get_all(
			"Servicedesk Contract",
			{"customer": self.customer, "active": 1, "name": ["!=", self.name or ""]},
			pluck="name",
		):
			other = frappe.get_doc("Servicedesk Contract", name)
			if self.end_date and getdate(other.start_date) > getdate(self.end_date):
				continue
			if other.end_date and getdate(other.end_date) < getdate(self.start_date):
				continue
			theirs = {t.issue_type for t in other.issue_types}
			if not mine or not theirs or mine & theirs:
				frappe.throw(
					_("Überschneidet sich mit {0} ({1}). Bitte Laufzeit oder Ticketarten trennen.").format(
						other.title, other.name
					)
				)

	@frappe.whitelist()
	def get_usage(self) -> list[dict]:
		"""Aktueller und die fünf vorigen Zeiträume."""
		self.check_permission("read")
		day, rows = getdate(nowdate()), []
		for _i in range(6):
			if day < getdate(self.start_date):
				break
			state = contracts.status(self, day)
			rows.append(state)
			if self.period not in contracts.MONTHS:
				break
			day = frappe.utils.add_days(state.start, -1)
		return rows

	@frappe.whitelist()
	def redistribute(self) -> int:
		self.check_permission("write")
		return contracts.redistribute(self, nowdate())
