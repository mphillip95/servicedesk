"""Wissensdatenbank. Artikel kommen aus Obsidian oder entstehen aus einem gelösten Ticket."""

import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, cstr, now_datetime
from frappe.utils.html_utils import sanitize_html

from servicedesk.utils import settings

DOCTYPE = "Servicedesk Article"
MAX_NOTES = 100
MAX_SIZE = 500_000


def check(ptype="read"):
	frappe.has_permission(DOCTYPE, ptype, throw=True)


# --- Suche im Ticket ---


@frappe.whitelist(methods=["GET"])
def search(text: str = "") -> list[dict]:
	check()
	rows = find(text, {"active": 1})
	for row in rows:
		row.obsidian = obsidian_url(row.path)
	return rows


def obsidian_url(path: str | None) -> str | None:
	vault = settings().obsidian_vault
	if not (vault and path):
		return None
	return f"obsidian://open?vault={quote(vault, safe='')}&file={quote(path, safe='')}"


@frappe.whitelist(methods=["GET"])
def get_obsidian_url(name: str) -> str | None:
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	return obsidian_url(doc.path)


def find(text: str, filters: dict, limit: int = 20) -> list[dict]:
	"""Treffer nach Zahl der gefundenen Wörter, Titel und Schlagwörter zählen dreifach."""
	words = [w for w in dict.fromkeys(re.findall(r"\w{3,}", cstr(text).lower()))][:8]
	or_filters = [[field, "like", f"%{word}%"] for word in words for field in ("title", "tags", "content")]
	if text.strip() and not words:
		return []
	rows = frappe.get_all(
		DOCTYPE,
		filters=filters,
		or_filters=or_filters or None,
		fields=["name", "title", "tags", "path", "portal", "content", "modified"],
		order_by="modified desc",
		limit_page_length=200,
	)
	for row in rows:
		head, body = f"{row.title} {row.tags or ''}".lower(), cstr(row.pop("content")).lower()
		row.score = sum(3 * (w in head) + (w in body) for w in words)
	return sorted(rows, key=lambda r: -r.score)[:limit]


def render(content: str, portal_only: bool) -> str:
	"""Markdown aus Obsidian als sicheres HTML. Verweise auf nicht freigegebene Artikel bleiben reiner Text."""

	def link(found):
		target, _sep, label = found.group(1).partition("|")
		title = target.split("#")[0].split("/")[-1].strip()
		label = (label or title or target).strip()
		filters = {"title": title, "active": 1, **({"portal": 1} if portal_only else {})}
		name = title and frappe.db.get_value(DOCTYPE, filters)
		if not name:
			return label
		url = f"/servicedesk/wissen?artikel={name}" if portal_only else f"/app/servicedesk-article/{name}"
		return f"[{label}]({url})"

	content = re.sub(r"%%.*?%%", "", content or "", flags=re.DOTALL)
	content = re.sub(r"!\[\[([^\]]+)\]\]", lambda m: f"*[Anhang: {m.group(1).split('|')[0]}]*", content)
	content = re.sub(r"\[\[([^\]]+)\]\]", link, content)
	return sanitize_html(frappe.utils.md_to_html(content) or "", always_sanitize=True)


@frappe.whitelist(methods=["GET"])
def preview(name: str) -> str:
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	return render(doc.content, portal_only=False)


@frappe.whitelist(methods=["POST"])
def create_from_ticket(issue: str, title: str) -> str:
	"""Entwurf aus Problem, Lösung und Zeiteinträgen. Er bleibt intern, bis ihn jemand freigibt."""
	check("create")
	ticket = frappe.get_doc("Issue", issue)
	ticket.check_permission("read")
	notes = frappe.get_all(
		"Ticket Time Entry",
		{"issue": issue, "description": ["is", "set"]},
		pluck="description",
		order_by="from_time",
	)
	solution = to_markdown(ticket.resolution_details) or "\n".join(f"- {n}" for n in notes)
	doc = frappe.new_doc(DOCTYPE)
	doc.update(
		{
			"title": title.strip()[:140],
			"tags": ticket.issue_type,
			"source_issue": issue,
			"content": f"## Problem\n\n{to_markdown(ticket.description)}\n\n## Lösung\n\n{solution}\n",
		}
	)
	doc.insert()
	return doc.name


def to_markdown(html: str | None) -> str:
	return cstr(frappe.utils.to_markdown(html)).strip() if html else ""


# --- Abgleich mit dem Obsidian-Plugin ---


@frappe.whitelist(methods=["POST"])
def manifest() -> dict:
	"""Was ERPNext schon kennt, und welche Artikel in Obsidian noch fehlen."""
	check("write")
	return {
		"known": {
			r.path: r.content_hash
			for r in frappe.get_all(
				DOCTYPE, {"path": ["is", "set"], "active": 1}, ["path", "content_hash"], limit_page_length=0
			)
		},
		"new": frappe.get_all(
			DOCTYPE,
			{"path": ["is", "not set"], "active": 1},
			["name", "title", "tags", "portal", "content", "source_issue"],
			limit_page_length=MAX_NOTES,
		),
	}


@frappe.whitelist(methods=["POST"])
def push(notes: list | str) -> dict:
	"""Übernimmt geänderte Notizen. Obsidian hat immer recht, ERPNext ändert solche Artikel nicht."""
	check("write")
	notes = frappe.parse_json(notes)
	if not isinstance(notes, list) or len(notes) > MAX_NOTES:
		frappe.throw(_("Höchstens {0} Notizen auf einmal.").format(MAX_NOTES))
	saved, skipped = 0, []
	for note in notes:
		path, content = clean_path(note.get("path")), cstr(note.get("content"))
		if not path or len(content) > MAX_SIZE:
			skipped.append(cstr(note.get("path")))
			continue
		# Beim ersten Abgleich eines Artikels aus ERPNext nennt das Plugin dessen Nummer
		name = frappe.db.get_value(DOCTYPE, {"path": path})
		if not name and note.get("name"):
			name = frappe.db.get_value(DOCTYPE, {"name": cstr(note["name"]), "path": ["is", "not set"]})
		doc = frappe.get_doc(DOCTYPE, name) if name else frappe.new_doc(DOCTYPE)
		tags = note.get("tags") or []
		doc.update(
			{
				"path": path,
				"title": cstr(note.get("title") or path.rsplit("/", 1)[-1].removesuffix(".md")).strip()[:140],
				"tags": ", ".join(cstr(t) for t in tags)[:140]
				if isinstance(tags, list)
				else cstr(tags)[:140],
				"portal": cint(note.get("portal") is True),
				"content": content,
				"content_hash": cstr(note.get("hash"))[:140],
				"active": 1,
				"last_sync": now_datetime(),
			}
		)
		doc.flags.sd_sync = True
		doc.save()
		saved += 1
	return {"saved": saved, "skipped": skipped}


@frappe.whitelist(methods=["POST"])
def remove(paths: list | str) -> int:
	"""In Obsidian gelöschte Notizen werden hier nur ausgeblendet."""
	check("write")
	count = 0
	for path in frappe.parse_json(paths) or []:
		name = frappe.db.get_value(DOCTYPE, {"path": clean_path(path), "active": 1})
		if name:
			doc = frappe.get_doc(DOCTYPE, name)
			doc.update({"active": 0, "last_sync": now_datetime()})
			doc.flags.sd_sync = True
			doc.save()
			count += 1
	return count


def clean_path(path) -> str:
	path = cstr(path).strip().strip("/")
	return path if path.endswith(".md") and len(path) <= 300 and ".." not in path.split("/") else ""


# --- Portal ---


def portal_enabled() -> bool:
	return bool(settings().wissen_portal)


def portal_articles(text: str = "") -> list[dict]:
	return [
		{"name": r.name, "title": r.title, "tags": r.tags}
		for r in find(text, {"active": 1, "portal": 1}, limit=50)
	]


def portal_article(name: str) -> dict:
	row = frappe.db.get_value(
		DOCTYPE, {"name": name, "active": 1, "portal": 1}, ["title", "content", "modified"], as_dict=True
	)
	if not row:
		frappe.throw(_("Diesen Artikel gibt es nicht oder er ist nicht freigegeben."), frappe.PermissionError)
	return {"title": row.title, "html": render(row.content, portal_only=True), "modified": row.modified}
