"""Liefert den Service Worker der App aus."""

import frappe
from werkzeug.wrappers import Response


@frappe.whitelist(allow_guest=True, methods=["GET"])
def worker() -> Response:
	# Aus /assets dürfte er nur /assets steuern, erst dieser Header erlaubt die Seiten des Servicedesks
	with open(frappe.get_app_path("servicedesk", "public", "pwa", "worker.js"), encoding="utf-8") as f:
		response = Response(f.read(), mimetype="text/javascript")
	response.headers["Service-Worker-Allowed"] = "/servicedesk"
	response.headers["Cache-Control"] = "no-cache"
	return response
