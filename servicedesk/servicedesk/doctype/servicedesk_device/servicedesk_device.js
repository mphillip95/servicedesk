frappe.ui.form.on("Servicedesk Device", {
	async refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button("Ticket anlegen", () =>
			frappe.new_doc("Issue", { sd_device: frm.docname, customer: frm.doc.customer })
		);
		if (!frm.doc.agent_id) return;
		const r = await frappe.call("servicedesk.integrations.tactical_rmm.get_links", { device: frm.docname });
		if (!r.message) return;
		frm.add_custom_button("Im RMM öffnen", () => window.open(r.message.agent, "_blank", "noopener"), "Tactical RMM");
		frm.add_custom_button("Fernsteuern", () => window.open(r.message.control, "_blank", "noopener"), "Tactical RMM");
	},
});
