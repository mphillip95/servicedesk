from servicedesk.api.portal import get_form_options
from servicedesk.portal_page import prepare

no_cache = 1


def get_context(context):
	prepare(context, "Neues Ticket")
	context.update(get_form_options())
