import frappe

from servicedesk import __version__


def redirect(location: str):
	frappe.local.flags.redirect_location = location
	raise frappe.Redirect(302)


def require_user(context, title: str):
	if frappe.session.user == "Guest":
		target = (
			frappe.utils.quoted(frappe.request.full_path.rstrip("?")) if frappe.request else "/servicedesk"
		)
		redirect(f"/login?redirect-to={target}")
	context.no_cache = 1
	context.show_sidebar = False
	context.title = title
	context.asset_version = __version__


def prepare(context, title: str):
	from servicedesk.api.knowledge import portal_enabled

	require_user(context, title)
	context.wissen = portal_enabled()
