import re

import frappe
from frappe import _
from frappe.model.document import Document


class ServicedeskSoftwareProduct(Document):
	def validate(self):
		self.cpe = (self.cpe or "").strip().lower()
		if not re.fullmatch(r"(?:[a-z0-9._\-]|\\[^\s])+:(?:[a-z0-9._\-]|\\[^\s])+", self.cpe):
			frappe.throw(_("Die NVD-Kennung hat die Form Hersteller:Produkt, z. B. 7-zip:7-zip."))
		if any(set(line.strip()) <= {"*", "?"} for line in self.patterns.splitlines() if line.strip()):
			frappe.throw(_("Ein Muster nur aus * würde jedes Programm treffen."))
		if self.has_value_changed("cpe") and not self.is_new():
			frappe.db.set_value("Servicedesk Software Version", {"product": self.name}, "checked_on", None)
