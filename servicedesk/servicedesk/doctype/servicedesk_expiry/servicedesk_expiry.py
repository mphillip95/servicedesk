import frappe
from frappe import _
from frappe.model.document import Document

from servicedesk import expiry


class ServicedeskExpiry(Document):
	def validate(self):
		if self.kind != "Zertifikat":
			self.host = self.check_error = None
		elif self.host and (self.has_value_changed("host") or not self.expires_on):
			try:
				self.expires_on, self.check_error = expiry.read_certificate(self.host), None
			except (OSError, ValueError) as e:
				self.check_error = f"{self.host} ist nicht erreichbar: {e}"[:500]
		if not self.expires_on and not self.check_error:
			frappe.throw(_("Bitte das Ablaufdatum eintragen."))
		if self.device and self.customer:
			owner = frappe.db.get_value("Servicedesk Device", self.device, "customer")
			if owner and owner != self.customer:
				frappe.throw(_("Das Gerät gehört zu einem anderen Kunden."))
