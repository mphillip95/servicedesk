frappe.ui.form.on("Customer", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(
			"Servicebericht",
			() => frappe.new_doc("Servicedesk Customer Report", { customer: frm.docname }),
			"Servicedesk"
		);
		frm.add_custom_button("Wartungsvertrag anlegen", () => frappe.new_doc("Servicedesk Contract", { customer: frm.docname }), "Servicedesk");
		if (frappe.model.can_create("Sales Invoice")) {
			frm.add_custom_button("Abrechnen", () => sd_billing(frm), "Servicedesk");
		}
		if (!frappe.user.has_role("System Manager")) return;
		frm.add_custom_button("Portalzugang anlegen", () => sd_portal_access(frm), "Servicedesk");
	},
});

function sd_billing(frm) {
	const month_end = frappe.datetime.add_days(frappe.datetime.month_start(), -1);
	const dialog = new frappe.ui.Dialog({
		title: "Rechnungsentwurf erstellen",
		fields: [
			{ fieldname: "to_date", fieldtype: "Date", label: "Leistungen bis einschließlich", reqd: 1, default: month_end, change: () => load() },
			{ fieldname: "preview", fieldtype: "HTML" },
		],
		primary_action_label: "Entwurf erstellen",
		primary_action: async ({ to_date }) => {
			const r = await frappe.call({
				method: "servicedesk.billing.create_invoice",
				args: { customer: frm.docname, to_date },
				btn: dialog.get_primary_btn(),
			});
			dialog.hide();
			frappe.set_route("Form", "Sales Invoice", r.message);
		},
	});
	async function load() {
		const to_date = dialog.get_value("to_date");
		if (!to_date) return;
		const { message: p } = await frappe.call({ method: "servicedesk.billing.preview", args: { customer: frm.docname, to_date }, type: "GET" });
		const esc = frappe.utils.escape_html;
		const lines = [
			`${format_number(p.hours, null, 2)} verrechenbare Stunden, ${format_currency(p.amount)}`,
			...p.fees.map((f) => `${esc(f.title)} ab ${frappe.datetime.str_to_user(f.start)}: ${format_currency(f.fee)}`),
			...(p.materials ? [`${p.materials} Materialpositionen aus Einsätzen`] : []),
		];
		const warnings = [];
		if (p.drafts.length) warnings.push(`${p.drafts.length === 1 ? "Ein Timesheet-Entwurf wird" : `${p.drafts.length} Timesheet-Entwürfe werden`} dabei gebucht. Die Zeiten darin lassen sich danach nicht mehr ändern.`);
		if (p.not_transferred) warnings.push(`${p.not_transferred} Zeiten sind nicht im Timesheet und fehlen auf der Rechnung. Der Grund steht am jeweiligen Zeiteintrag.`);
		dialog.get_field("preview").$wrapper.html(
			`<ul>${lines.map((l) => `<li>${l}</li>`).join("")}</ul>${warnings.map((w) => `<p class="text-warning">${w}</p>`).join("")}`
		);
	}
	dialog.show();
	load();
}

function sd_portal_access(frm) {
	const dialog = new frappe.ui.Dialog({
		title: "Portalzugang anlegen",
		fields: [
			{ fieldname: "email", fieldtype: "Data", options: "Email", label: "E-Mail", reqd: 1, default: frm.doc.email_id },
			{ fieldname: "first_name", fieldtype: "Data", label: "Vorname", reqd: 1 },
			{ fieldname: "last_name", fieldtype: "Data", label: "Nachname" },
			{ fieldname: "send_welcome", fieldtype: "Check", label: "Willkommensmail mit Link zum Passwort senden", default: 1 },
		],
		primary_action_label: "Anlegen",
		primary_action: async (values) => {
			await frappe.call({
				method: "servicedesk.api.tickets.create_portal_access",
				args: { ...values, customer: frm.docname },
				btn: dialog.get_primary_btn(),
			});
			dialog.hide();
			frappe.show_alert({ message: "Zugang angelegt", indicator: "green" });
			frm.reload_doc();
		},
	});
	dialog.show();
}
