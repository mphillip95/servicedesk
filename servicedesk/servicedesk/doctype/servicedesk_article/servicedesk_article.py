import frappe
from frappe import _
from frappe.model.document import Document


class ServicedeskArticle(Document):
	def validate(self):
		if self.path and not self.is_new() and not self.flags.sd_sync:
			for field in ("title", "tags", "portal", "content"):
				if self.has_value_changed(field):
					frappe.throw(
						_("Dieser Artikel wird in Obsidian bearbeitet, sonst gingen Änderungen verloren.")
					)
