frappe.ui.form.on("Servicedesk Settings", {
	refresh(frm) {
		const save = async () => { if (frm.is_dirty()) await frm.save(); };
		frm.add_custom_button("E-Mail-Einrichtung prüfen", async () => {
			await save();
			const { message } = await frm.call({ method: "check_mail", doc: frm.doc });
			frappe.msgprint({
				title: "E-Mail-Einrichtung",
				indicator: message.length ? "orange" : "green",
				message: message.length
					? `<ul>${message.map((m) => `<li>${frappe.utils.escape_html(m)}</li>`).join("")}</ul>`
					: "Alles eingerichtet. Kundenantworten landen im Ticket.",
			});
		});
		if (frm.doc.m365_enabled) {
			frm.add_custom_button("Kalender testen", async () => {
				await save();
				const { message: r } = await frappe.call({ method: "servicedesk.appointments.test_calendar", type: "GET", freeze: true });
				const esc = frappe.utils.escape_html;
				frappe.msgprint({
					title: "Microsoft-365-Kalender",
					indicator: r.ok ? "green" : "red",
					message: r.ok
						? `Verbunden. ${r.busy} belegte Zeiten in den nächsten 7 Tagen.${r.slots.length ? `<br>Nächste buchbare Termine:<br>${r.slots.map(esc).join("<br>")}` : "<br>Nach den Buchungsregeln ist gerade nichts frei."}`
						: esc(r.error),
				});
			});
		}
		if (frm.doc.vuln_unknown) {
			frm.add_custom_button("Nicht geprüfte Software", () => {
				const rows = JSON.parse(frm.doc.vuln_unknown);
				frappe.msgprint({
					title: "Ohne Zuordnung, daher nicht geprüft",
					wide: true,
					message: `<p>Um ein Programm mitzuprüfen, legen Sie es unter „Servicedesk Software Product“ an.</p>
						<table class="table table-sm"><thead><tr><th>Name</th><th class="text-right">Geräte</th></tr></thead><tbody>${rows
							.map(([name, count]) => `<tr><td>${frappe.utils.escape_html(name)}</td><td class="text-right">${count}</td></tr>`)
							.join("")}</tbody></table>`,
				});
			});
		}
		if (!frm.doc.rmm_enabled) return;
		if (frm.doc.vuln_enabled) {
			frm.add_custom_button("Software jetzt prüfen", async () => {
				await save();
				await frm.call({ method: "check_software", doc: frm.doc });
				frappe.show_alert({ message: "Die Prüfung läuft im Hintergrund, beim ersten Mal bis zu einer Stunde.", indicator: "blue" });
			});
		}
		frm.add_custom_button("RMM jetzt abgleichen", async () => {
			await save();
			const r = await frm.call({ method: "sync_now", doc: frm.doc, freeze: true, freeze_message: "Clients werden abgeglichen …" });
			await frm.reload_doc();
			frappe.msgprint({ title: "Tactical RMM", message: frappe.utils.escape_html(r.message), indicator: "green" });
		});
	},
});
