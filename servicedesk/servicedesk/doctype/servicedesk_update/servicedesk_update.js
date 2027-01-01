frappe.ui.form.on("Servicedesk Update", {
	refresh(frm) {
		if (frm.doc.status === "Wartet" && frappe.user.has_role("Servicedesk Updates")) {
			frm.add_custom_button("Abbrechen", () =>
				frappe.confirm("Dieses Update nicht installieren?", async () => {
					await frappe.call({ method: "servicedesk.integrations.updates.cancel", args: { update: frm.docname }, freeze: true });
					await frm.reload_doc();
				})
			);
		}
	},
});
