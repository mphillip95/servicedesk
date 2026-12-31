import frappe

from servicedesk import __version__


def prepare(context, title: str):
	if frappe.session.user == "Guest":
		target = (
			frappe.utils.quoted(frappe.request.full_path.rstrip("?")) if frappe.request else "/servicedesk"
		)
		frappe.local.flags.redirect_location = f"/login?redirect-to={target}"
		raise frappe.Redirect(302)
	context.no_cache = 1
	context.show_sidebar = False
	context.title = title
	context.asset_version = __version__
