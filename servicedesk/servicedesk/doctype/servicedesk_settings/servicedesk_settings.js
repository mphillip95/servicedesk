frappe.ui.form.on("Servicedesk Settings", {
	refresh(frm) {
		if (!frm.doc.rmm_enabled) return;
		frm.add_custom_button("RMM jetzt abgleichen", async () => {
			if (frm.is_dirty()) await frm.save();
			const r = await frm.call({ method: "sync_now", doc: frm.doc, freeze: true, freeze_message: "Clients werden abgeglichen …" });
			await frm.reload_doc();
			frappe.msgprint({ title: "Tactical RMM", message: frappe.utils.escape_html(r.message), indicator: "green" });
		});
	},
});
