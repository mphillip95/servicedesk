from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.document import Document


class ServicedeskSettings(Document):
	def validate(self):
		for field in ("rmm_api_url", "rmm_web_url"):
			value = (self.get(field) or "").strip().rstrip("/")
			if value:
				url = urlparse(value)
				if url.scheme != "https" or not url.hostname:
					frappe.throw(
						_(
							"{0} muss mit https:// beginnen, sonst ginge der API-Schlüssel unverschlüsselt übers Netz."
						).format(self.meta.get_label(field))
					)
			self.set(field, value)

	@frappe.whitelist()
	def sync_now(self) -> str:
		frappe.only_for("System Manager")
		from servicedesk.integrations.tactical_rmm import sync

		return sync()
