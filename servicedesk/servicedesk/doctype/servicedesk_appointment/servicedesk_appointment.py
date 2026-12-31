import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime

from servicedesk import appointments
from servicedesk.integrations import m365


class ServicedeskAppointment(Document):
	def validate(self):
		if get_datetime(self.ends_on) <= get_datetime(self.starts_on):
			frappe.throw(_("Das Ende muss nach dem Beginn liegen."))
		self.customer = frappe.db.get_value("Issue", self.issue, "customer")
		self.subject = frappe.db.get_value("Issue", self.issue, "subject")

	def on_update(self):
		before = self.get_doc_before_save()
		appointments.push(self, before)
		appointments.announce(self, before)

	def on_trash(self):
		if self.event_id and appointments.synced(self):
			try:
				m365.delete_event(self.event_id)
			except m365.CalendarError as e:
				frappe.throw(
					_("Der Termin steht noch im Kalender und ließ sich dort nicht löschen: {0}").format(e)
				)
