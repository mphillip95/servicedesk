(() => {
	const base = frappe.listview_settings["Issue"] || {};
	const colors = { Neu: "orange", Zugewiesen: "blue", "In Bearbeitung": "cyan", "Wartet auf Kunde": "yellow", Geschlossen: "gray" };
	frappe.listview_settings["Issue"] = {
		...base,
		add_fields: [...(base.add_fields || []), "sd_status", "sd_responsible"],
		filters: [["sd_status", "!=", "Geschlossen"]],
		get_indicator: (doc) => [doc.sd_status || "Neu", colors[doc.sd_status] || "orange", `sd_status,=,${doc.sd_status}`],
		onload(listview) {
			const show = async (filters) => {
				await listview.filter_area.clear(false);
				await listview.filter_area.add([["Issue", "sd_status", "!=", "Geschlossen"], ...filters]);
			};
			listview.page.add_inner_button("Meine Tickets", () => show([["Issue", "sd_responsible", "=", frappe.session.user]]));
			listview.page.add_inner_button("Ohne Verantwortlichen", () => show([["Issue", "sd_responsible", "is", "not set"]]));
		},
	};
})();
