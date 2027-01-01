// Auswahl der Geräte für ein Update, gemeinsam für Ticket und Programmversion
window.servicedesk_updates = async (args) => {
	const { message: rows } = await frappe.call({ method: "servicedesk.integrations.updates.get_candidates", args, type: "GET" });
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	if (!rows.length) return frappe.msgprint("Kein verbundenes Gerät mit dieser Software gefunden.");
	const reason = (r) => (r.running ? "Update läuft schon" : r.package ? "" : "kein Paket hinterlegt");
	const dialog = new frappe.ui.Dialog({
		title: "Updates verteilen",
		size: "large",
		fields: [
			{ fieldname: "list", fieldtype: "HTML" },
			{ fieldname: "start_after", fieldtype: "Datetime", label: "Frühestens ab", description: "Leer = sofort. Offene Programme können dabei geschlossen werden." },
		],
		primary_action_label: "Update starten",
		primary_action: ({ start_after }) => {
			const chosen = dialog.$wrapper.find("[data-row]:checked").get().map((el) => rows[el.dataset.row]);
			if (!chosen.length) return frappe.msgprint("Bitte mindestens ein Gerät auswählen.");
			const lines = chosen.map((r) => `<li>${esc(r.product)} auf <b>${esc(r.hostname)}</b>${r.device_type === "Server" ? " (Server)" : ""}, ${esc(r.customer_name || "ohne Kunde")}</li>`);
			frappe.confirm(
				`<p>Jeweils die neueste Version wird ${start_after ? `ab ${frappe.datetime.str_to_user(start_after)}` : "sofort"} installiert:</p><ul>${lines.join("")}</ul><p>Ausgeschaltete Geräte folgen, sobald sie wieder online sind, höchstens 7 Tage lang.</p>`,
				async () => {
					const r = await frappe.call({
						method: "servicedesk.integrations.updates.start",
						args: { items: chosen.map(({ device, product }) => ({ device, product })), start_after, issue: args.issue },
						btn: dialog.get_primary_btn(),
					});
					dialog.hide();
					frappe.show_alert({ message: `${r.message} ${r.message === 1 ? "Update" : "Updates"} beauftragt`, indicator: "green" });
					frappe.set_route("List", "Servicedesk Update");
				}
			);
		},
	});
	dialog.get_field("list").$wrapper.html(`<div style="max-height:380px;overflow:auto"><table class="table table-sm">
		<thead><tr><th><input type="checkbox" data-all aria-label="Alle Arbeitsplätze auswählen"></th><th>Programm</th><th>Gerät</th><th>Kunde</th><th>Installiert</th><th>Behoben ab</th><th>Status</th></tr></thead>
		<tbody>${rows
			.map(
				(r, i) => `<tr><td><input type="checkbox" data-row="${i}" ${reason(r) ? "disabled" : ""} ${r.device_type === "Server" ? "data-server" : ""} aria-label="${esc(r.hostname)}"></td>
				<td>${esc(r.product)}</td><td>${esc(r.hostname)}${r.device_type === "Server" ? ' <span class="indicator-pill orange">Server</span>' : ""}</td>
				<td>${esc(r.customer_name)}</td><td>${esc(r.version)}</td><td>${esc(r.fixed_in)}</td><td>${esc(reason(r) || r.status)}</td></tr>`
			)
			.join("")}</tbody></table></div><p class="text-muted small">Oben links wählt alle Arbeitsplätze aus. Server müssen Sie einzeln anhaken.</p>`);
	dialog.$wrapper.find("[data-all]").on("change", (e) =>
		dialog.$wrapper.find("[data-row]:not(:disabled):not([data-server])").prop("checked", e.target.checked)
	);
	dialog.show();
};
