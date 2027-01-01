"""Durchläuft den ganzen Weg im echten Browser: Kunde meldet, Techniker bearbeitet, Kunde sieht das Ergebnis."""

import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8000"
OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
PAGES = []
PASSWORD = "Sd-Test-4711!"


def login(browser, user, password=PASSWORD, **kwargs):
	context = browser.new_context(base_url=BASE, locale="de-AT", **kwargs)
	response = context.request.post("/api/method/login", form={"usr": user, "pwd": password})
	assert response.ok, response.text()
	page = context.new_page()
	page.errors = []
	PAGES.append(page)
	page.on("pageerror", lambda e: page.errors.append(str(e)))
	return page


def shot(page, name):
	page.wait_for_timeout(600)
	page.screenshot(path=OUT / f"{name}.png", full_page=True)


def check_width(page):
	width = page.evaluate("document.documentElement.scrollWidth")
	assert width <= 390, f"{page.url} ist am Handy {width}px breit"


def run_app(browser, customer):
	"""Dasselbe als App am Handy: Techniker arbeitet ein Ticket ab, Kunde sieht es, Offline-Seite."""
	phone = login(
		browser, "tech@example.com", viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True
	)
	phone.goto("/servicedesk/start")
	expect(phone).to_have_url(re.compile("/servicedesk/technik"))
	expect(phone.get_by_role("heading", name="Tickets")).to_be_visible(timeout=20000)
	expect(phone.locator(".list a").first).to_be_visible()
	shot(phone, "30-app-liste")
	check_width(phone)
	phone.get_by_role("link", name="Neu", exact=True).click()
	phone.get_by_label("Kunde").fill("Muster")
	phone.get_by_role("button", name="Muster Bau GmbH").click(timeout=20000)
	phone.get_by_label("Betreff").fill("Monitor flackert")
	phone.get_by_label("Beschreibung").fill("Vor Ort gemeldet")
	shot(phone, "31-app-neu")
	phone.get_by_role("button", name="Ticket anlegen").click()
	expect(phone.get_by_role("heading", name="Monitor flackert")).to_be_visible(timeout=20000)
	phone.get_by_role("button", name="Jetzt bearbeiten").click()
	expect(phone.locator("#clock")).to_be_visible(timeout=20000)
	expect(phone.locator("main .status")).to_have_text("In Bearbeitung")
	shot(phone, "32-app-ticket")
	check_width(phone)
	phone.get_by_role("radio", name="Interne Notiz").check()
	phone.get_by_label("Text", exact=True).fill("Kabel war lose")
	phone.get_by_role("button", name="Notiz speichern").click()
	expect(phone.locator("article.intern")).to_contain_text("Kabel war lose", timeout=20000)
	phone.get_by_label("Text", exact=True).fill("Der Monitor ist repariert.")
	phone.get_by_label("Auch per E-Mail").uncheck()
	phone.locator("input[type=file]").set_input_files(
		{"name": "foto.txt", "mimeType": "text/plain", "buffer": b"Foto"}
	)
	phone.get_by_role("button", name="Senden").click()
	expect(phone.locator("article.wir")).to_contain_text("foto.txt", timeout=20000)
	phone.locator("#clock").get_by_role("button", name="Stoppen").click()
	phone.get_by_label("Was wurde gemacht?").fill("Kabel getauscht")
	shot(phone, "33-app-uhr")
	phone.get_by_role("button", name="Speichern", exact=True).click()
	expect(phone.locator(".times")).to_contain_text("Kabel getauscht", timeout=20000)
	expect(phone.locator("#clock")).to_be_hidden()
	shot(phone, "34-app-verlauf")
	check_width(phone)

	customer.goto("/servicedesk/start")
	expect(customer).to_have_url(re.compile("/servicedesk$"))
	customer.evaluate("document.documentElement.classList.add('sd-app')")
	expect(customer.locator(".sdp-bar")).to_be_visible()
	expect(customer.locator(".navbar").first).to_be_hidden()
	expect(customer.get_by_text("Monitor flackert")).to_be_visible()
	shot(customer, "35-app-kunde")
	check_width(customer)

	manifest = phone.context.new_cdp_session(phone).send("Page.getAppManifest")
	assert manifest["url"] and not manifest["errors"], manifest
	phone.evaluate("async () => { await navigator.serviceWorker.ready }")
	phone.context.set_offline(True)
	phone.goto("/servicedesk/technik")
	expect(phone.get_by_role("heading", name="Keine Verbindung")).to_be_visible()
	shot(phone, "36-app-offline")
	return phone


def run(p):
	browser = p.chromium.launch()
	customer = login(browser, "kunde@example.com", viewport={"width": 1100, "height": 800})
	customer.goto("/servicedesk")
	shot(customer, "01-portal-leer")
	customer.goto("/servicedesk/neu")
	customer.get_by_label("Betreff").fill("Drucker am Empfang druckt nicht")
	customer.get_by_label("Beschreibung").fill("Seit heute früh blinkt die rote Lampe.\nBitte um Hilfe.")
	customer.get_by_label("Betroffenes Gerät").select_option(index=1)
	customer.locator("input[name=files]").set_input_files(
		{"name": "fehler.txt", "mimeType": "text/plain", "buffer": b"Fehler 0x4711"}
	)
	shot(customer, "02-portal-neu")
	customer.get_by_role("button", name="Ticket absenden").click()
	customer.wait_for_url(re.compile(r"/servicedesk/ticket\?name="))
	name = customer.locator("[data-ticket]").get_attribute("data-ticket")
	expect(customer.get_by_role("link", name="fehler.txt")).to_be_visible()

	tech = login(browser, "tech@example.com", viewport={"width": 1400, "height": 1000})
	tech.goto("/app/issue")
	expect(tech.get_by_text("Drucker am Empfang").first).to_be_visible(timeout=60000)
	shot(tech, "03-ticketliste")
	tech.goto(f"/app/issue/{name}")
	tech.get_by_role("button", name="Jetzt bearbeiten").click(timeout=60000)
	expect(tech.locator(".sd-timer-bar")).to_be_visible()
	expect(tech.locator(".indicator-pill", has_text="In Bearbeitung").first).to_be_visible()
	tech.wait_for_timeout(2500)
	shot(tech, "04-uhr-laeuft")
	tech.locator(".sd-timer-bar").get_by_role("button", name="Stoppen").click()
	dialog = tech.locator(".modal.show")
	dialog.locator("[data-fieldname=description] textarea").fill("Papierstau behoben, Walze gereinigt")
	shot(tech, "05-uhr-gestoppt")
	dialog.get_by_role("button", name="Speichern").click()
	expect(tech.locator(".sd-times")).to_contain_text("Papierstau behoben", timeout=20000)
	expect(tech.locator(".sd-times")).to_contain_text("TS-")
	shot(tech, "06-zeiten-am-ticket")

	tech.get_by_role("button", name="Antwort an Kunden").click()
	dialog = tech.locator(".modal.show")
	dialog.locator(".ql-editor[contenteditable=true]").fill("Der Drucker läuft wieder.")
	dialog.get_by_label("Auch per E-Mail senden an").uncheck()
	shot(tech, "06b-antwort")
	dialog.get_by_role("button", name="Senden").click()
	expect(dialog).to_be_hidden(timeout=20000)

	change = tech.evaluate(
		"""async (first) => (await frappe.db.insert({doctype: "Issue", subject: "Neue Firewall",
		customer: (await frappe.db.get_value("Issue", first, "customer")).message.customer,
		issue_type: "Change Request"})).name""",
		name,
	)
	tech.goto(f"/app/issue/{change}")
	expect(tech.get_by_text("braucht eine Freigabe").first).to_be_visible(timeout=60000)
	expect(tech.get_by_text("Wartung Muster Bau").first).to_be_visible()
	tech.get_by_role("button", name="Servicedesk", exact=True).click()
	tech.get_by_role("link", name="Freigabe beim Kunden einholen").click()
	dialog = tech.locator(".modal.show")
	dialog.locator("[data-fieldname=text] textarea").fill(
		"Austausch der Firewall, 480 Euro\nAusfall etwa 1 Stunde"
	)
	dialog.get_by_role("button", name="Senden").click()
	expect(tech.get_by_text("Der Kunde wurde um Freigabe gebeten").first).to_be_visible(timeout=20000)
	tech.keyboard.press("Escape")
	shot(tech, "13-freigabe-ticket")
	customer.goto(f"/servicedesk/ticket?name={change}")
	expect(customer.get_by_text("Bitte um Ihre Freigabe").first).to_be_visible()
	shot(customer, "14-freigabe-portal")
	customer.get_by_role("button", name="Freigeben").click()
	expect(customer.get_by_role("heading", name="Freigegeben")).to_be_visible(timeout=20000)
	customer.goto("/servicedesk")
	expect(customer.get_by_text("Stunden verbraucht")).to_be_visible()
	shot(customer, "15-portal-liste")
	customer.goto("/servicedesk/wissen")
	customer.get_by_role("link", name="Drucker neu starten").click()
	expect(customer.get_by_text("Netzstecker")).to_be_visible()
	shot(customer, "16-portal-wissen")
	tech.goto(f"/app/issue/{name}")
	tech.get_by_role("button", name="Wissen", exact=True).click(timeout=60000)
	expect(tech.locator(".sd-article").first).to_be_visible(timeout=20000)
	shot(tech, "17-wissen")
	customer.goto(f"/servicedesk/ticket?name={name}")

	expect(customer.get_by_text("Der Drucker läuft wieder.")).to_be_visible()
	expect(customer.get_by_text("Toni").first).to_be_visible()
	shot(customer, "07-portal-ticket")
	customer.set_viewport_size({"width": 390, "height": 800})
	shot(customer, "08-portal-handy")
	width = customer.evaluate("document.documentElement.scrollWidth")
	assert width <= 390, f"Portal ist am Handy {width}px breit"

	admin = login(browser, "Administrator", "admin", viewport={"width": 1400, "height": 1000})
	admin.goto("/app/servicedesk")
	expect(admin.get_by_text("Offene Tickets").first).to_be_visible(timeout=60000)
	expect(admin.get_by_text("Service und Technik").first).to_be_visible()
	shot(admin, "09-arbeitsbereich")
	admin.goto("/app/servicedesk-settings")
	shot(admin, "10-einstellungen")
	contract = admin.evaluate("async () => (await frappe.db.get_list('Servicedesk Contract'))[0].name")
	admin.goto(f"/app/servicedesk-contract/{contract}")
	expect(admin.get_by_text("Verbraucht").first).to_be_visible(timeout=30000)
	shot(admin, "18-vertrag")
	tech.goto("/app/servicedesk-software-version")
	expect(tech.get_by_text("PC-EMPFANG").first).to_be_visible(timeout=60000)
	shot(tech, "23-software-liste")
	tech.goto("/app/servicedesk-software-version/7-Zip 22.01")
	expect(tech.locator("[data-fieldname=devices_html] a").first).to_have_text("PC-EMPFANG", timeout=60000)
	shot(tech, "24-software-geraete")
	tech.get_by_role("button", name="Update verteilen").click()
	dialog = tech.locator(".modal.show")
	dialog.locator("[data-all]").check(timeout=20000)
	expect(dialog.locator("[data-row]")).to_be_checked()
	shot(tech, "25-update-auswahl")
	dialog.get_by_role("button", name="Update starten").click()
	tech.locator(".modal.show").last.get_by_role("button", name="Yes").click()
	expect(tech.locator(".list-row .indicator-pill", has_text="Wartet").first).to_be_visible(timeout=30000)
	shot(tech, "26-updates")
	tech.goto("/app/servicedesk-uebersicht")
	expect(tech.get_by_text("Stundenkontingente")).to_be_visible(timeout=60000)
	expect(tech.locator(".sd-chart svg").first).to_be_visible(timeout=20000)
	tech.wait_for_timeout(1500)
	shot(tech, "19-uebersicht")
	tech.goto(f"/app/issue/{name}")
	tech.get_by_role("button", name="Servicedesk", exact=True).click(timeout=60000)
	tech.get_by_role("link", name="Checkliste einfügen").click()
	dialog = tech.locator(".modal.show")
	dialog.locator("[data-fieldname=text] input").first.fill("Toner bestellen")
	dialog.get_by_role("button", name="Einfügen").click()
	box = tech.locator(".sd-check input").first
	box.check(timeout=20000)
	expect(tech.locator(".sd-check .done").first).to_be_visible(timeout=20000)
	shot(tech, "20-checkliste")
	customer.goto(f"/servicedesk/termin?name={name}")
	customer.locator(".sdp-slots label").first.click(timeout=20000)
	customer.get_by_label("Adresse").fill("Hauptstraße 1\n12345 Musterstadt")
	shot(customer, "21-termin-buchen")
	customer.get_by_role("button", name="Termin verbindlich buchen").click()
	expect(customer.get_by_text("Vor-Ort-Termin am")).to_be_visible(timeout=20000)
	shot(customer, "22-termin-gebucht")
	tech.goto(f"/app/issue/{name}")
	expect(tech.get_by_text("Vor-Ort-Einsatz:").first).to_be_visible(timeout=60000)
	created = admin.evaluate(
		"""async () => (await frappe.db.insert({doctype: "Servicedesk Customer Report",
		customer: (await frappe.db.get_value("Customer", {customer_name: "Muster Bau GmbH"}, "name")).message.name,
		from_date: frappe.datetime.month_start(), to_date: frappe.datetime.month_end()})).name"""
	)
	admin.goto(f"/app/servicedesk-customer-report/{created}")
	expect(admin.locator(".sd-preview")).to_contain_text("Papierstau behoben", timeout=30000)
	shot(admin, "11-auswertung")
	for generator in ("",):
		pdf = admin.context.request.get(
			"/api/method/frappe.utils.print_format.download_pdf",
			params={
				"doctype": "Servicedesk Customer Report",
				"name": created,
				"format": "Servicedesk Kundenauswertung",
				**({"pdf_generator": generator} if generator else {}),
			},
		)
		if pdf.ok and pdf.body()[:4] == b"%PDF":
			(OUT / "12-servicebericht.pdf").write_bytes(pdf.body())
			break
		print("PDF", generator or "Standard", pdf.status, pdf.text()[:500])
	else:
		raise AssertionError("Kein PDF erzeugt")

	phone = run_app(browser, customer)

	errors = [e for page in (customer, tech, admin, phone) for e in page.errors]
	assert not errors, errors
	print("Browsertest vollständig durchlaufen")


with sync_playwright() as p:
	try:
		run(p)
	except Exception:
		for i, page in enumerate(PAGES):
			page.screenshot(path=OUT / f"99-fehler-{i}.png")
			print("Seite", i, page.url, page.errors)
		raise
