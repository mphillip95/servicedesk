const SD_COLORS = { Neu: "orange", Zugewiesen: "blue", "In Bearbeitung": "cyan", Geschlossen: "gray" };

frappe.ui.form.on("Issue", {
	setup(frm) {
		frm.set_query("sd_responsible", () => ({ filters: { user_type: "System User", enabled: 1 } }));
		frm.set_query("sd_device", () => ({
			filters: frm.doc.customer ? { customer: frm.doc.customer, active: 1 } : { active: 1 },
		}));
		$(document).on(`servicedesk_timer.${frappe.scrub(frm.doctype)}`, () => {
			if (cur_frm === frm && !frm.is_new()) {
				sd_render_buttons(frm);
				sd_render_times(frm);
			}
		});
	},

	refresh(frm) {
		if (frm.is_new()) return;
		frm.page.set_indicator(frm.doc.sd_status, SD_COLORS[frm.doc.sd_status]);
		sd_render_buttons(frm);
		sd_render_times(frm);
	},
});

async function sd_reload(frm) {
	await frm.reload_doc();
}

function sd_render_buttons(frm) {
	const timer = servicedesk.timer.current;
	const here = timer && timer.issue === frm.docname;
	const closed = frm.doc.sd_status === "Geschlossen";
	for (const label of ["Close", "Reopen"]) frm.remove_custom_button(__(label));
	for (const label of ["Jetzt bearbeiten", "Uhr stoppen", "Übernehmen", "Antwort an Kunden", "Schließen", "Wieder öffnen"]) {
		frm.remove_custom_button(label);
	}
	// Ungespeicherte Änderungen gingen beim Neuladen verloren, deshalb vorher speichern
	const run = (action) => async () => {
		if (frm.is_dirty()) await frm.save();
		await action();
		await sd_reload(frm);
	};

	if (here) {
		frm.add_custom_button("Uhr stoppen", run(() => servicedesk.timer.stop())).addClass("btn-danger");
	} else if (!closed) {
		frm.add_custom_button("Jetzt bearbeiten", run(() => servicedesk.timer.start(frm.docname))).addClass("btn-primary");
	}
	if (!closed && frm.doc.sd_responsible !== frappe.session.user) {
		frm.add_custom_button("Übernehmen", run(() => frappe.call("servicedesk.api.tickets.take", { issue: frm.docname })));
	}
	frm.add_custom_button("Antwort an Kunden", () => sd_reply(frm));
	frm.add_custom_button(
		closed ? "Wieder öffnen" : "Schließen",
		run(() =>
			frappe.call("servicedesk.api.tickets.set_status", {
				issue: frm.docname,
				status: closed ? (frm.doc.sd_responsible ? "Zugewiesen" : "Neu") : "Geschlossen",
			})
		)
	);
}

function sd_reply(frm) {
	const files = (frm.attachments?.get_attachments() || []).map((f) => ({ label: frappe.utils.escape_html(f.file_name), value: f.name }));
	const dialog = new frappe.ui.Dialog({
		title: "Antwort an Kunden",
		size: "large",
		fields: [
			{ fieldname: "content", fieldtype: "Text Editor", label: "Nachricht", reqd: 1 },
			{ fieldname: "files", fieldtype: "MultiCheck", label: "Anhänge des Tickets mitschicken", options: files, hidden: !files.length },
			{ fieldname: "send_email", fieldtype: "Check", label: `Auch per E-Mail senden${frm.doc.raised_by ? ` an ${frappe.utils.escape_html(frm.doc.raised_by)}` : ""}`, default: 1 },
			{ fieldname: "close", fieldtype: "Check", label: "Ticket danach schließen", default: 0 },
		],
		primary_action_label: "Senden",
		primary_action: async (values) => {
			const r = await frappe.call({
				method: "servicedesk.api.tickets.reply",
				args: { ...values, files: values.files || [], issue: frm.docname },
				btn: dialog.get_primary_btn(),
			});
			dialog.hide();
			await sd_reload(frm);
			if (r.message.email_error) {
				frappe.msgprint({
					title: "Im Portal sichtbar, aber keine E-Mail verschickt",
					message: frappe.utils.escape_html(r.message.email_error),
					indicator: "orange",
				});
			}
		},
	});
	dialog.show();
}

async function sd_render_times(frm) {
	const box = frm.get_field("sd_time_html").$wrapper;
	const issue = frm.docname;
	const { message: rows } = await frappe.call({ method: "servicedesk.api.timer.entries", args: { issue }, type: "GET" });
	if (frm.docname !== issue) return;
	const esc = frappe.utils.escape_html;
	const time = (v) => (v ? frappe.datetime.str_to_user(v) : "läuft");
	const body = rows
		.map(
			(r, i) => `<tr>
			<td>${time(r.from_time)}</td><td>${time(r.to_time)}</td><td>${esc(r.user_name || r.user)}</td>
			<td>${esc(r.description || r.activity_type || "")}${r.sync_error ? `<div class="text-danger small">Nicht im Timesheet: ${esc(r.sync_error)}</div>` : ""}</td>
			<td class="text-right">${r.to_time ? format_number(r.hours, null, 2) : servicedesk.timer.format(r.elapsed)}</td>
			<td class="text-right">${format_number(r.billing_hours, null, 2)}</td>
			<td>${r.timesheet ? `<a href="${frappe.utils.get_form_link("Timesheet", r.timesheet)}">${esc(r.timesheet)}</a>` : ""}</td>
			<td class="text-right text-nowrap">${
				r.booked || !r.to_time
					? r.booked ? "gebucht" : ""
					: `<button class="btn btn-xs btn-default" data-edit="${i}">Bearbeiten</button>
					${r.sync_error ? `<button class="btn btn-xs btn-default" data-retry="${i}">Übertragen</button>` : ""}
					<button class="btn btn-xs btn-default" data-delete="${i}">Löschen</button>`
			}</td></tr>`
		)
		.join("");
	box.html(`<div class="sd-times">
		${rows.length ? `<div class="table-responsive"><table class="table table-sm"><thead><tr><th>Von</th><th>Bis</th><th>Bearbeiter</th><th>Leistung</th><th class="text-right">Stunden</th><th class="text-right">Verrechenbar</th><th>Timesheet</th><th></th></tr></thead><tbody>${body}</tbody></table></div>` : `<p class="text-muted">Noch keine Zeit erfasst.</p>`}
		<button class="btn btn-sm btn-default" data-add>Zeit nachtragen</button></div>`);

	const refresh = () => $(document).trigger("servicedesk_timer");
	box.find("[data-add]").on("click", () => servicedesk.timer.edit({ issue }));
	box.find("[data-edit]").on("click", (e) => servicedesk.timer.edit({ ...rows[e.currentTarget.dataset.edit], issue }));
	box.find("[data-retry]").on("click", async (e) => {
		const r = await frappe.call("servicedesk.api.timer.retry_timesheet", { name: rows[e.currentTarget.dataset.retry].name });
		servicedesk.timer.report(r.message);
		refresh();
	});
	box.find("[data-delete]").on("click", (e) =>
		frappe.confirm("Diesen Zeiteintrag löschen? Er verschwindet auch aus dem Timesheet.", async () => {
			await frappe.call("servicedesk.api.timer.delete_entry", { name: rows[e.currentTarget.dataset.delete].name });
			refresh();
		})
	);
}
