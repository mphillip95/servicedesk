frappe.ui.form.on("Servicedesk Article", {
	refresh(frm) {
		const synced = Boolean(frm.doc.path);
		for (const field of ["title", "tags", "portal", "content"]) frm.set_df_property(field, "read_only", synced);
		frm.set_intro(synced ? "Dieser Artikel wird in Obsidian bearbeitet." : "");
		if (!synced) return;
		frm.add_custom_button("In Obsidian öffnen", async () => {
			const { message: url } = await frappe.call({ method: "servicedesk.api.knowledge.get_obsidian_url", args: { name: frm.docname }, type: "GET" });
			if (!url) return frappe.msgprint("Bitte zuerst den Namen des Vaults in den Servicedesk-Einstellungen eintragen.");
			window.open(url, "_self");
		});
	},
});
