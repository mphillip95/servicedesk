import math

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_to_date, cint, get_datetime, now_datetime, time_diff_in_hours

from servicedesk import contracts
from servicedesk import timesheet as ts
from servicedesk.utils import is_manager, settings


class TicketTimeEntry(Document):
	def before_validate(self):
		self.user = self.user or frappe.session.user

	def validate(self):
		self.check_owner()
		self.check_not_booked()
		self.customer = frappe.db.get_value("Issue", self.issue, "customer")
		self.employee = frappe.db.get_value("Employee", {"user_id": self.user, "status": "Active"})
		self.from_time = get_datetime(self.from_time).replace(microsecond=0)
		if self.to_time:
			self.to_time = get_datetime(self.to_time).replace(microsecond=0)
			self.set_hours()
			contracts.apply(self)
		else:
			self.hours = self.billing_hours = 0
			self.check_single_timer()

	def check_owner(self):
		if self.user != frappe.session.user and not (is_manager() or self.flags.ignore_permissions):
			frappe.throw(
				_("Zeiten anderer Mitarbeiter darf nur ein Projektmanager ändern."), frappe.PermissionError
			)

	def check_not_booked(self):
		if ts.is_booked(self.timesheet):
			frappe.throw(
				_(
					"Diese Zeit ist im Timesheet {0} bereits gebucht und kann nicht mehr geändert werden."
				).format(self.timesheet)
			)

	def set_hours(self):
		if self.to_time <= self.from_time:
			frappe.throw(_("Das Ende muss nach dem Beginn liegen."))
		# Eine Minute Spielraum: wer sofort wieder stoppt, bekommt mindestens eine Sekunde gutgeschrieben
		if self.to_time > add_to_date(now_datetime(), minutes=1):
			frappe.throw(_("Das Ende liegt in der Zukunft."))
		self.hours = time_diff_in_hours(self.to_time, self.from_time)
		self.billing_hours = (
			round_up(self.hours, cint(settings().billing_increment)) if self.is_billable else 0
		)

	def check_single_timer(self):
		other = frappe.db.get_value(
			"Ticket Time Entry",
			{"user": self.user, "to_time": ["is", "not set"], "name": ["!=", self.name or ""]},
			"issue",
		)
		if other:
			frappe.throw(_("Es läuft bereits eine Uhr auf Ticket {0}.").format(other))

	def on_update(self):
		if self.to_time:
			ts.push_to_timesheet(self)
			if self.contract:
				contracts.warn(self.contract, self.from_time)
		ts.update_issue_totals(self.issue)
		self.publish()

	def on_trash(self):
		self.check_owner()
		self.check_not_booked()
		ts.remove_from_timesheet(self)

	def after_delete(self):
		ts.update_issue_totals(self.issue)
		self.publish()

	def publish(self):
		frappe.publish_realtime("servicedesk_timer", user=self.user, after_commit=True)


def round_up(hours: float, increment: int) -> float:
	if increment <= 0:
		return hours
	# Sekunden statt Stunden, damit z. B. exakt 15 Minuten nicht durch Rundungsreste zu 30 werden
	seconds = round(hours * 3600)
	return math.ceil(seconds / (increment * 60)) * increment / 60
