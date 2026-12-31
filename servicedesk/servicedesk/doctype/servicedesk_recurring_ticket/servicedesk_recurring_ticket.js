frappe.ui.form.on("Servicedesk Recurring Ticket", {
	setup(frm) {
		frm.set_query("responsible", () => ({ filters: { user_type: "System User", enabled: 1 } }));
		frm.set_query("device", () => ({ filters: frm.doc.customer ? { customer: frm.doc.customer, active: 1 } : { active: 1 } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button("Ticket jetzt anlegen", async () => {
			const r = await frm.call("create_now");
			frappe.set_route("Form", "Issue", r.message);
		});
	},
});
