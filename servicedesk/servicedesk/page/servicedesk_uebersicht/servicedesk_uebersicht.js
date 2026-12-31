frappe.pages["servicedesk-uebersicht"].on_page_load = (wrapper) => {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: "Servicedesk-Übersicht", single_column: true });
	const box = $(`<div class="sd-overview"></div>`).appendTo(page.main);
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	const link = (doctype, name, text) => `<a href="${frappe.utils.get_form_link(doctype, name)}">${esc(text || name)}</a>`;
	const date = (v) => esc(frappe.datetime.str_to_user(v));
	const hours = (v) => format_number(v, null, 1);
	const panel = (title, body, wide) => `<section class="sd-panel${wide ? " wide" : ""}"><h4>${title}</h4>${body}</section>`;
	const list = (rows, draw, empty) =>
		rows.length ? `<ul>${rows.map((r) => `<li>${draw(r)}</li>`).join("")}</ul>` : `<p class="text-muted">${empty}</p>`;

	async function load() {
		const { message: d } = await frappe.call({ method: "servicedesk.api.overview.load", type: "GET" });
		const most = Math.max(1, ...d.customers.map((c) => c.count));
		box.html(`
			<div class="sd-cards">${d.cards.map((c, i) => `<button class="sd-card" data-card="${i}"><strong>${c.count}</strong><span>${esc(c.label)}</span></button>`).join("")}</div>
			<div class="sd-panels">
				${panel("Stunden pro Woche", `<div class="sd-chart"></div>`, true)}
				${panel("Nächste Vor-Ort-Einsätze", list(d.appointments, (a) => `${link("Servicedesk Appointment", a.name, a.subject || a.issue)}<small>${date(a.starts_on)}, ${esc(a.customer)}</small>`, "Keine geplant."))}
				${panel("Laufende Uhren", list(d.clocks, (c) => `${link("Issue", c.issue, `${c.issue} ${c.subject || ""}`)}<small>${esc(c.user_name)} seit ${date(c.from_time)}</small>`, "Gerade läuft keine Uhr."))}
				${panel("Meiste Störungen, 90 Tage", list(d.customers, (c) => `${link("Customer", c.customer, c.label)}<span class="sd-bar"><i style="width:${(c.count / most) * 100}%"></i></span><b>${c.count}</b>`, "Keine Störungen."))}
				${panel("Stundenkontingente", list(d.contracts, (c) => `${link("Servicedesk Contract", c.name, c.title)}<span class="sd-bar${c.percent >= 80 ? " hot" : ""}"><i style="width:${Math.min(100, c.percent)}%"></i></span><b>${c.percent} %</b><small>${hours(c.used)} von ${hours(c.total)} Std., ${esc(c.customer)}</small>`, "Keine laufenden Verträge."))}
				${panel("Läuft in 60 Tagen ab", list(d.expiries, (e) => `${link("Servicedesk Expiry", e.name, e.title)}<small>${esc(e.kind)}, ${date(e.expires_on)}${e.customer ? `, ${esc(e.customer)}` : ""}</small>`, "Nichts."))}
			</div>`);
		box.find("[data-card]").on("click", (e) => {
			// Mehrere Bedingungen zum selben Feld erwartet die Liste als JSON-Texte
			const filters = Object.entries(d.cards[e.currentTarget.dataset.card].filters);
			frappe.route_options = Object.fromEntries(
				filters.map(([field, v]) => [field, Array.isArray(v) && Array.isArray(v[0]) ? v.map((x) => JSON.stringify(x)) : v])
			);
			frappe.set_route("List", "Issue", "List");
		});
		new frappe.Chart(box.find(".sd-chart")[0], {
			type: "bar",
			height: 220,
			colors: ["#0f5c6e", "#7fb3be", "#c3ccce"],
			data: {
				labels: d.weeks.map((w) => frappe.datetime.str_to_user(w.start).slice(0, 5)),
				datasets: [
					{ name: "Verrechenbar", values: d.weeks.map((w) => w.billing) },
					{ name: "Im Vertrag", values: d.weeks.map((w) => w.contract) },
					{ name: "Sonstige", values: d.weeks.map((w) => Math.max(0, Math.round((w.hours - w.billing - w.contract) * 100) / 100)) },
				],
			},
			barOptions: { stacked: true },
			tooltipOptions: { formatTooltipY: (v) => `${format_number(v || 0, null, 2)} Std.` },
		});
	}
	page.set_secondary_action("Aktualisieren", load, "refresh");
	wrapper.sd_load = load;
};
frappe.pages["servicedesk-uebersicht"].on_page_show = (wrapper) => wrapper.sd_load();
