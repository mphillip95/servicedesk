frappe.ui.form.on("Servicedesk Software Version", {
	async refresh(frm) {
		if (frappe.user.has_role("Servicedesk Updates")) {
			frm.add_custom_button("Update verteilen", () => servicedesk_updates({ version: frm.docname })).addClass("btn-primary");
		}
		const { message: rows } = await frappe.call({
			method: "servicedesk.integrations.vulnerabilities.get_devices",
			args: { version: frm.docname },
			type: "GET",
		});
		const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
		const link = (doctype, name, text) => `<a href="${frappe.utils.get_form_link(doctype, name)}">${esc(text || name)}</a>`;
		frm.get_field("devices_html").$wrapper.html(
			rows.length
				? `<table class="table table-sm"><thead><tr><th>Gerät</th><th>Kunde</th><th>Angemeldet</th><th>Status</th></tr></thead><tbody>${rows
						.map(
							(r) => `<tr><td>${link("Servicedesk Device", r.name, r.hostname)}</td>
							<td>${r.customer ? link("Customer", r.customer, r.customer_name) : `<span class="text-muted">${esc(r.rmm_client)} (nicht zugeordnet)</span>`}</td>
							<td>${esc(r.logged_in_user)}</td><td>${esc(r.status)}</td></tr>`
						)
						.join("")}</tbody></table>`
				: `<p class="text-muted">Auf keinem aktiven Gerät installiert.</p>`
		);
	},
});
