frappe.ui.form.on("Servicedesk Appointment", {
	refresh(frm) {
		if (frm.is_new()) {
			if (!frm.doc.technician) frm.set_value("technician", frappe.session.user);
			return;
		}
		if (frm.doc.sync_error) frm.set_intro(frappe.utils.escape_html(frm.doc.sync_error), "orange");
		if (frm.doc.status !== "Bestätigt") return;
		if (frm.doc.technician === frappe.session.user) {
			frm.add_custom_button("Erledigt und Zeit erfassen", async () => {
				if (frm.is_dirty()) await frm.save();
				const r = await frappe.call("servicedesk.appointments.finish", { appointment: frm.docname });
				await frm.reload_doc();
				if (r.message) {
					frappe.msgprint({ title: "Zeit gespeichert, aber nicht im Timesheet", message: frappe.utils.escape_html(r.message), indicator: "orange" });
				}
			}).addClass("btn-primary");
		}
		frm.add_custom_button("Absagen", () =>
			frappe.confirm("Termin absagen? Der Kunde bekommt eine E-Mail, und der Kalendereintrag wird gelöscht.", async () => {
				await frm.set_value("status", "Abgesagt");
				await frm.save();
			})
		);
	},
	starts_on(frm) {
		if (!frm.doc.starts_on) return;
		if (!frm.doc.ends_on || frm.doc.ends_on <= frm.doc.starts_on) {
			frm.set_value("ends_on", moment(frm.doc.starts_on).add(1, "hour").format("YYYY-MM-DD HH:mm:ss"));
		}
	},
});
