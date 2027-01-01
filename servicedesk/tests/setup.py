import frappe
from frappe.utils import nowdate


def before_tests():
	"""Richtet eine leere Testinstanz einmalig ein. Auf einer eingerichteten Instanz passiert nichts."""
	if frappe.get_all("Company", limit=1):
		return
	from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

	year = nowdate()[:4]
	setup_complete(
		{
			"currency": "EUR",
			"full_name": "Test Admin",
			"email": "admin@example.com",
			"password": "Sd-Test-4711!",
			"company_name": "Servicedesk Test GmbH",
			"company_abbr": "STG",
			"timezone": "Europe/Vienna",
			"country": "Austria",
			"fy_start_date": f"{year}-01-01",
			"fy_end_date": f"{year}-12-31",
			"language": "English",
			"chart_of_accounts": "Standard",
		}
	)
	frappe.db.commit()


def make_user(email: str, roles: list, user_type="System User", first_name=None) -> str:
	if not frappe.db.exists("User", email):
		user = frappe.new_doc("User")
		user.update(
			{
				"email": email,
				"first_name": first_name or email.split("@")[0],
				"user_type": user_type,
				"send_welcome_email": 0,
				"new_password": "Sd-Test-4711!",
			}
		)
		for role in roles:
			user.append("roles", {"role": role})
		user.flags.ignore_password_policy = True
		user.insert(ignore_permissions=True)
	return email


def make_customer(name: str, portal_user: str | None = None) -> str:
	if frappe.db.exists("Customer", {"customer_name": name}):
		return frappe.db.get_value("Customer", {"customer_name": name})
	customer = frappe.new_doc("Customer")
	customer.update({"customer_name": name, "customer_type": "Company"})
	if portal_user:
		customer.append("portal_users", {"user": portal_user})
	customer.insert(ignore_permissions=True)
	return customer.name


def make_employee(user: str) -> str:
	name = frappe.db.get_value("Employee", {"user_id": user})
	if name:
		return name
	if not frappe.db.exists("Gender", "Other"):
		frappe.get_doc({"doctype": "Gender", "gender": "Other"}).insert(ignore_permissions=True)
	employee = frappe.new_doc("Employee")
	employee.update(
		{
			"first_name": frappe.db.get_value("User", user, "first_name"),
			"company": frappe.get_all("Company", pluck="name", limit=1)[0],
			"user_id": user,
			"gender": "Other",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"status": "Active",
		}
	)
	employee.insert(ignore_permissions=True)
	return employee.name


def make_activity(name="Service", rate=100) -> str:
	if not frappe.db.exists("Activity Type", name):
		frappe.get_doc({"doctype": "Activity Type", "activity_type": name, "billing_rate": rate}).insert(
			ignore_permissions=True
		)
	return name


def make_item(name: str) -> str:
	if not frappe.db.exists("Item", name):
		item = frappe.new_doc("Item")
		item.update(
			{
				"item_code": name,
				"item_name": name,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}
		)
		item.insert(ignore_permissions=True)
	return name


def demo():
	"""Beispieldaten für den Browsertest."""
	before_tests()
	make_user(
		"tech@example.com",
		["Support Team", "Employee", "Projects User", "Servicedesk Updates"],
		first_name="Toni",
	)
	make_user("kunde@example.com", ["Customer"], "Website User", first_name="Karin")
	make_employee("tech@example.com")
	customer = make_customer("Muster Bau GmbH", "kunde@example.com")
	make_activity()
	frappe.db.set_single_value("Servicedesk Settings", {"default_activity_type": "Service"})
	conf = frappe.get_doc("Servicedesk Settings")
	conf.update(
		{
			**{"m365_enabled": 1, "m365_user": "tech@example.com", "m365_mailbox": "tech@example.com"},
			**{"m365_tenant": "test", "m365_client": "test", "m365_secret": "test", "booking_enabled": 1},
			**{"rmm_enabled": 1, "rmm_api_url": "https://rmm.example.com", "rmm_api_key": "test"},
			**{"patch_enabled": 1, "patch_api_key": "test"},
		}
	)
	conf.save(ignore_permissions=True)
	device = frappe.new_doc("Servicedesk Device")
	device.update(
		{
			"hostname": "PC-EMPFANG",
			"agent_id": "agent-demo",
			"customer": customer,
			"operating_system": "Windows 11 Pro",
		}
	)
	device.insert(ignore_permissions=True)
	from servicedesk.integrations import vulnerabilities

	software = [{"name": "7-Zip 22.01 (x64)", "version": "22.01"}]
	vulnerabilities.save_software(
		device, software, vulnerabilities.load_products(), vulnerabilities.Counter()
	)
	vulnerabilities.update_device_names()
	contract = frappe.new_doc("Servicedesk Contract")
	contract.update(
		{
			"title": "Wartung Muster Bau",
			"customer": customer,
			"start_date": f"{nowdate()[:4]}-01-01",
			"included_hours": 5,
			"period": "Monat",
		}
	)
	contract.insert(ignore_permissions=True)
	article = frappe.new_doc("Servicedesk Article")
	article.update(
		{
			"title": "Drucker neu starten",
			"tags": "Drucker",
			"portal": 1,
			"content": "## Schritte\n\n1. Drucker ausschalten\n2. Netzstecker ziehen, **30 Sekunden** warten\n3. Wieder einschalten",
		}
	)
	article.insert(ignore_permissions=True)
	frappe.db.commit()


def forget_patches():
	"""Nur in der CI: Eine Neuinstallation hakt alle Patches ungelaufen ab. Danach führt migrate sie wirklich aus."""
	frappe.db.delete("Patch Log", {"patch": ["like", "%servicedesk%"]})
