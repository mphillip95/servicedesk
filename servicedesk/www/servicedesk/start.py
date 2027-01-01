from servicedesk.portal_page import redirect, require_user
from servicedesk.utils import has_app_permission

no_cache = 1


def get_context(context):
	"""Startseite der installierten App: Techniker und Kunden landen jeweils auf ihrer Ansicht."""
	require_user(context, "Servicedesk")
	redirect("/servicedesk/technik" if has_app_permission() else "/servicedesk")
