frappe.listview_settings["Servicedesk Device"] = {
	add_fields: ["status", "active"],
	get_indicator(doc) {
		if (!doc.active) return ["Entfernt", "gray", "active,=,0"];
		const colors = { Online: "green", Offline: "orange", "Überfällig": "red" };
		return doc.status ? [doc.status, colors[doc.status], `status,=,${doc.status}`] : ["Manuell", "blue", "status,=,"];
	},
};
