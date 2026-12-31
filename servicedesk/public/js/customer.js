frappe.ui.form.on("Customer", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(
			"Servicebericht",
			() => frappe.new_doc("Servicedesk Customer Report", { customer: frm.docname }),
			"Servicedesk"
		);
		frm.add_custom_button("Wartungsvertrag anlegen", () => frappe.new_doc("Servicedesk Contract", { customer: frm.docname }), "Servicedesk");
		if (!frappe.user.has_role("System Manager")) return;
		frm.add_custom_button("Portalzugang anlegen", () => sd_portal_access(frm), "Servicedesk");
	},
});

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
