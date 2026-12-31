frappe.ui.form.on("Servicedesk Customer Report", {
	setup(frm) {
		if (frm.is_new() && !frm.doc.from_date) {
			// Vorschlag: voriger Monat
			const last = frappe.datetime.add_months(frappe.datetime.month_start(), -1);
			frm.set_value("from_date", last);
			frm.set_value("to_date", frappe.datetime.add_days(frappe.datetime.month_start(), -1));
		}
	},
	refresh(frm) {
		const box = frm.get_field("preview").$wrapper;
		if (frm.is_new()) {
			box.html(`<p class="text-muted">Nach dem Speichern erscheint hier die Vorschau.</p>`);
			return;
		}
		frm.add_custom_button("PDF öffnen", () => {
			const args = new URLSearchParams({
				doctype: frm.doctype,
				name: frm.docname,
				format: "Servicedesk Kundenauswertung",
				no_letterhead: 0,
			});
			window.open(`/api/method/frappe.utils.print_format.download_pdf?${args}`);
		}).addClass("btn-primary");
		frm.add_custom_button(frm.doc.sent_on ? "Erneut senden" : "An Kunden senden", () =>
			frappe.prompt(
				[{ fieldname: "send_to", fieldtype: "Data", options: "Email", label: "Senden an", reqd: 1, default: frm.doc.send_to, description: frm.doc.include_internal ? "Achtung: Der Bericht enthält auch Tickets, die im Portal verborgen sind." : "" }],
				async ({ send_to }) => {
					await frm.set_value("send_to", send_to);
					if (frm.is_dirty()) await frm.save();
					await frm.call({ method: "send_to_customer", doc: frm.doc, freeze: true, freeze_message: "PDF wird erstellt …" });
					await frm.reload_doc();
					frappe.show_alert({ message: "Bericht ist unterwegs", indicator: "green" });
				},
				"Bericht als PDF senden",
				"Senden"
			)
		);
		frm.call("get_preview").then((r) => box.html(`<div class="sd-preview">${r.message}</div>`));
	},
});
