import frappe

from servicedesk.api.knowledge import portal_article, portal_articles, portal_enabled
from servicedesk.portal_page import prepare

no_cache = 1


def get_context(context):
	prepare(context, "Hilfe und Anleitungen")
	if not portal_enabled():
		raise frappe.PageDoesNotExistError
	context.search = (frappe.form_dict.get("q") or "")[:100]
	name = frappe.form_dict.get("artikel")
	if name:
		context.article = portal_article(name)
		context.title = context.article["title"]
	else:
		context.articles = portal_articles(context.search)
