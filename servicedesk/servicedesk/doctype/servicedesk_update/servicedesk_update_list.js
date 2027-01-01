frappe.listview_settings["Servicedesk Update"] = {
	get_indicator: (doc) => {
		const colors = { Wartet: "gray", "Läuft": "blue", Aktualisiert: "green", "Nicht aktualisiert": "orange", Fehlgeschlagen: "red", Unklar: "orange", Abgebrochen: "gray" };
		return [doc.status, colors[doc.status], `status,=,${doc.status}`];
	},
};
