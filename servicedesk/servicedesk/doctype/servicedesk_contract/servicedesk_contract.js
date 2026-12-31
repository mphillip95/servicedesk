frappe.ui.form.on("Servicedesk Contract", {
	async refresh(frm) {
		const box = frm.get_field("usage").$wrapper;
		if (frm.is_new()) return box.empty();
		frm.add_custom_button("Kontingent neu verteilen", () =>
			frappe.confirm(
				"Alle noch nicht gebuchten Zeiten des laufenden Zeitraums werden nach Datum neu auf das Kontingent verteilt. Fortfahren?",
				async () => {
					const r = await frm.call("redistribute");
					frappe.show_alert({ message: `${r.message} Zeiteinträge neu verteilt`, indicator: "green" });
					frm.refresh();
				}
			)
		);
		const { message: rows } = await frm.call("get_usage");
		const date = (d) => (d ? frappe.datetime.str_to_user(d) : "unbefristet");
		const h = (v) => format_number(v, null, 2);
		box.html(
			rows.length
				? `<table class="table table-sm"><thead><tr><th>Zeitraum</th><th class="text-right">Enthalten</th><th class="text-right">Übertrag</th><th class="text-right">Verbraucht</th><th class="text-right">Rest</th></tr></thead><tbody>${rows
						.map(
							(r) => `<tr><td>${date(r.start)} bis ${date(r.end)}</td><td class="text-right">${h(r.included)}</td><td class="text-right">${h(r.carried)}</td>
							<td class="text-right">${h(r.used)} (${r.percent} %)</td><td class="text-right">${h(r.remaining)}</td></tr>`
						)
						.join("")}</tbody></table>`
				: `<p class="text-muted">Der Vertrag hat noch nicht begonnen.</p>`
		);
	},
});
