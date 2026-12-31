"""Microsoft-365-Kalender über Microsoft Graph. Gelesen werden nur Zeiten, keine Betreffs fremder Termine."""

from datetime import datetime, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe import _
from frappe.utils import get_datetime
from frappe.utils.data import get_system_timezone

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
TIMEOUT = (5, 20)
# Alles andere gilt als belegt, auch "mit Vorbehalt" und "abwesend"
FREE = ("free", "workingElsewhere")


class CalendarError(Exception):
	pass


def conf():
	return frappe.get_cached_doc("Servicedesk Settings")


def get_token() -> str:
	c = conf()
	key = f"sd_m365_token:{c.m365_tenant}:{c.m365_client}"
	token = frappe.cache.get_value(key)
	if token:
		return token
	data = send(
		"POST",
		f"{LOGIN}/{quote(c.m365_tenant or '', safe='')}/oauth2/v2.0/token",
		data={
			"client_id": c.m365_client,
			"client_secret": c.get_password("m365_secret", raise_exception=False),
			"scope": "https://graph.microsoft.com/.default",
			"grant_type": "client_credentials",
		},
	)
	frappe.cache.set_value(
		key, data["access_token"], expires_in_sec=max(60, int(data.get("expires_in", 3600)) - 300)
	)
	return data["access_token"]


def forget_token():
	c = conf()
	frappe.cache.delete_value(f"sd_m365_token:{c.m365_tenant}:{c.m365_client}")


def send(method: str, url: str, **kwargs) -> dict:
	try:
		response = requests.request(method, url, timeout=TIMEOUT, allow_redirects=False, **kwargs)
	except requests.RequestException as e:
		raise CalendarError(_("Microsoft 365 ist nicht erreichbar ({0}).").format(type(e).__name__)) from e
	if response.status_code == 404:
		raise frappe.DoesNotExistError
	try:
		data = response.json() if response.content else {}
	except ValueError:
		data = {}
	if response.status_code >= 300:
		if response.status_code in (401, 403):
			forget_token()
		error = data.get("error")
		detail = error.get("message") if isinstance(error, dict) else data.get("error_description") or error
		detail = str(detail).splitlines()[0][:300] if detail else ""
		raise CalendarError(f"Microsoft 365: HTTP {response.status_code} {detail}".strip())
	return data


def call(method: str, path: str, **kwargs) -> dict:
	url = (
		path
		if path.startswith(GRAPH + "/")
		else f"{GRAPH}/users/{quote(conf().m365_mailbox, safe='@')}{path}"
	)
	headers = {"Authorization": f"Bearer {get_token()}", "Prefer": 'outlook.timezone="UTC"'}
	return send(method, url, headers=headers, **kwargs)


def to_utc(moment) -> str:
	local = get_datetime(moment).replace(tzinfo=ZoneInfo(get_system_timezone()))
	return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def to_local(value: str):
	"""Graph liefert UTC mit sieben Nachkommastellen und ohne Zeitzone."""
	moment = datetime.fromisoformat(value.split(".")[0].rstrip("Z")).replace(tzinfo=timezone.utc)
	return moment.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def get_busy(start, end) -> list[tuple]:
	"""Belegte Zeiten in Ortszeit samt Kennung, damit eigene Einsätze erkannt werden."""
	data = call(
		"GET",
		"/calendarView",
		params={
			"startDateTime": to_utc(start) + "Z",
			"endDateTime": to_utc(end) + "Z",
			"$select": "id,start,end,showAs,isCancelled",
			"$top": 200,
		},
	)
	busy = []
	while True:
		for event in data.get("value", []):
			if event.get("isCancelled") or event.get("showAs") in FREE:
				continue
			busy.append((*times(event), event.get("id")))
		following = data.get("@odata.nextLink")
		if not following:
			return busy
		data = call("GET", following)


def times(event: dict) -> tuple:
	return to_local(event["start"]["dateTime"]), to_local(event["end"]["dateTime"])


def payload(doc) -> dict:
	url = frappe.utils.get_url_to_form("Issue", doc.issue)
	lines = [
		f"Ticket {doc.issue}: {doc.subject or ''}",
		doc.address and f"Adresse: {doc.address}",
		doc.phone and f"Telefon: {doc.phone}",
		doc.note and f"Hinweis: {doc.note}",
		url,
	]
	name = doc.customer and frappe.db.get_value("Customer", doc.customer, "customer_name")
	return {
		"subject": f"Vor Ort: {name or ''} – {doc.subject or doc.issue}"[:250],
		"start": {"dateTime": to_utc(doc.starts_on), "timeZone": "UTC"},
		"end": {"dateTime": to_utc(doc.ends_on), "timeZone": "UTC"},
		"location": {"displayName": (doc.address or "").replace("\n", ", ")[:250]},
		"body": {"contentType": "text", "content": "\n".join(filter(None, lines))},
		"showAs": "busy",
	}


def create_event(doc) -> str:
	# Mit transactionId legt Microsoft bei einer Wiederholung keinen zweiten Termin an
	return call(
		"POST", "/events", json={**payload(doc), "transactionId": f"servicedesk-{doc.name}-{doc.creation}"}
	)["id"]


def update_event(doc) -> None:
	call("PATCH", f"/events/{quote(doc.event_id, safe='')}", json=payload(doc))


def delete_event(event_id: str) -> None:
	try:
		call("DELETE", f"/events/{quote(event_id, safe='')}")
	except frappe.DoesNotExistError:
		pass


def get_event(event_id: str) -> dict | None:
	try:
		event = call(
			"GET", f"/events/{quote(event_id, safe='')}", params={"$select": "id,start,end,isCancelled"}
		)
	except frappe.DoesNotExistError:
		return None
	return None if event.get("isCancelled") else event
