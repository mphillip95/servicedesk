import frappe
from frappe.sessions import get_csrf_token

from servicedesk.portal_page import redirect, require_user
from servicedesk.utils import has_app_permission

no_cache = 1


def get_context(context):
	require_user(context, "Servicedesk")
	if not has_app_permission():
		redirect("/servicedesk")
	# Wer sich frisch am Handy anmeldet, hat ohne den Desk noch kein Token
	get_csrf_token()
	context.me = frappe.session.user
