"""Freigabe, bevor gearbeitet wird. Der Kunde entscheidet im Portal, das Team kann auch selbst freigeben."""

import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime

PENDING, APPROVED, REJECTED = "Ausstehend", "Freigegeben", "Abgelehnt"


def validate(doc):
	from servicedesk.events.issue import WORKING

	before = doc.get_doc_before_save()
	if not before or before.issue_type != doc.issue_type:
		needed = bool(
			doc.issue_type and frappe.db.get_value("Issue Type", doc.issue_type, "sd_needs_approval")
		)
		if needed and not doc.sd_approval:
			doc.sd_approval = PENDING
		elif not needed and doc.sd_approval == PENDING and not doc.sd_approval_requested:
			doc.sd_approval = None

	starts = doc.sd_status == WORKING and (not before or before.sd_status != WORKING)
	if starts and doc.sd_approval == PENDING:
		frappe.throw(_("Die Freigabe steht noch aus. Bitte zuerst einholen oder selbst freigeben."))
	if starts and doc.sd_approval == REJECTED:
		frappe.throw(_("Die Freigabe wurde abgelehnt."))


def request(doc, text: str):
	doc.update(
		{
			"sd_approval": PENDING,
			"sd_approval_requested": 1,
			"sd_approval_text": text,
			"sd_approval_by": None,
			"sd_approval_on": None,
			"sd_approval_note": None,
		}
	)


def record(doc, approved: bool, note: str | None):
	"""Hält fest, wer wann entschieden hat. Gespeichert wird vom Aufrufer."""
	from servicedesk.events.issue import WAITING, open_state

	doc.update(
		{
			"sd_approval": APPROVED if approved else REJECTED,
			"sd_approval_by": frappe.utils.get_fullname(),
			"sd_approval_on": now_datetime(),
			"sd_approval_note": (note or "").strip() or None,
		}
	)
	if doc.sd_status == WAITING:
		doc.sd_status = open_state(doc.sd_responsible)


def describe(doc) -> str:
	text = f"{doc.sd_approval} von {doc.sd_approval_by}"
	return escape_html(f"{text}: {doc.sd_approval_note}" if doc.sd_approval_note else text)
