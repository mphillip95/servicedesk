const SD_COLORS = { Neu: "orange", Zugewiesen: "blue", "In Bearbeitung": "cyan", "Wartet auf Kunde": "yellow", Geschlossen: "gray" };

frappe.ui.form.on("Issue", {
	setup(frm) {
		frm.set_query("sd_responsible", () => ({ filters: { user_type: "System User", enabled: 1 } }));
		frm.set_query("sd_device", () => ({
			filters: frm.doc.customer ? { customer: frm.doc.customer, active: 1 } : { active: 1 },
		}));
		frm.set_query("sd_parent", () => ({ filters: { name: ["!=", frm.docname], sd_status: ["!=", "Geschlossen"], sd_parent: ["is", "not set"] } }));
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
		sd_load_context(frm);
		sd_render_checklist(frm);
	},
});

async function sd_reload(frm) {
	await frm.reload_doc();
}

async function sd_load_context(frm) {
	const issue = frm.docname;
	const { message } = await frappe.call({ method: "servicedesk.api.tickets.context", args: { issue }, type: "GET" });
	if (frm.docname !== issue) return;
	frm.sd = message;
	const esc = frappe.utils.escape_html;
	const link = (t) => `<a href="${frappe.utils.get_form_link("Issue", t.name)}">${esc(t.name)}</a>`;
	const lines = [];
	if (frm.doc.sd_approval === "Ausstehend") {
		lines.push(
			frm.doc.sd_approval_requested
				? "Der Kunde wurde um Freigabe gebeten. Bis dahin lässt sich die Uhr nicht starten."
				: "Dieses Ticket braucht eine Freigabe, bevor gearbeitet wird."
		);
	}
	if (frm.doc.sd_approval === "Abgelehnt") lines.push("Die Freigabe wurde abgelehnt.");
	if (message.contract) {
		const c = message.contract;
		const n = (v) => format_number(v, null, 2);
		lines.push(`${esc(c.title)}: ${n(c.used)} von ${n(c.total)} Std. verbraucht, ${n(c.remaining)} Std. übrig.`);
	}
	for (const a of message.appointments) {
		lines.push(`Vor-Ort-Einsatz: <a href="${frappe.utils.get_form_link("Servicedesk Appointment", a.name)}">${frappe.datetime.str_to_user(a.starts_on)}</a>`);
	}
	if (frm.doc.sd_merged_into) {
		lines.push(`Zusammengeführt mit <a href="${frappe.utils.get_form_link("Issue", frm.doc.sd_merged_into)}">${esc(frm.doc.sd_merged_into)}</a>. Dort geht es weiter.`);
	}
	if (message.children.length) {
		lines.push(
			`Verknüpfte Tickets: ${message.children
				.map((t) => `${link(t)} ${esc(t.subject)} (${esc([t.customer_name, t.sd_status].filter(Boolean).join(", "))})`)
				.join("; ")}`
		);
	}
	frm.set_intro("");
	if (lines.length) frm.set_intro(lines.join("<br>"), frm.doc.sd_approval === "Ausstehend" ? "orange" : "blue");
}

const SD_GROUP = "Servicedesk";

function sd_render_buttons(frm) {
	const timer = servicedesk.timer.current;
	const here = timer && timer.issue === frm.docname;
	const closed = frm.doc.sd_status === "Geschlossen";
	const pending = frm.doc.sd_approval === "Ausstehend";
	for (const label of ["Close", "Reopen"]) frm.remove_custom_button(__(label));
	for (const label of ["Jetzt bearbeiten", "Uhr stoppen", "Übernehmen", "Antwort an Kunden", "Schließen", "Wieder öffnen", "Wissen"]) {
		frm.remove_custom_button(label);
	}
	for (const label of ["Freigabe beim Kunden einholen", "Selbst freigeben", "Freigabe ablehnen", "Auf Kunden warten", "Als Wissensartikel speichern", "Checkliste einfügen", "Vor-Ort-Einsatz planen", "Zusammenführen"]) {
		frm.remove_custom_button(label, SD_GROUP);
	}
	if (frm.doc.sd_merged_into) return;
	if (frm.doc.sd_source === "Schwachstellen" && frappe.user.has_role("Servicedesk Updates")) {
		frm.add_custom_button("Updates verteilen", () => servicedesk_updates({ issue: frm.docname }));
	}
	// Ungespeicherte Änderungen gingen beim Neuladen verloren, deshalb vorher speichern
	const run = (action) => async () => {
		if (frm.is_dirty()) await frm.save();
		await action();
		await sd_reload(frm);
	};
	const set_status = (status, linked = 0) =>
		frappe.call("servicedesk.api.tickets.set_status", { issue: frm.docname, status, linked });

	if (here) {
		frm.add_custom_button("Uhr stoppen", run(() => servicedesk.timer.stop())).addClass("btn-danger");
	} else if (!closed) {
		const start = run(() => servicedesk.timer.start(frm.docname));
		frm.add_custom_button("Jetzt bearbeiten", pending ? () => sd_decide(frm, true, start) : start).addClass("btn-primary");
	}
	if (!closed && frm.doc.sd_responsible !== frappe.session.user) {
		frm.add_custom_button("Übernehmen", run(() => frappe.call("servicedesk.api.tickets.take", { issue: frm.docname })));
	}
	frm.add_custom_button("Antwort an Kunden", () => sd_reply(frm));
	frm.add_custom_button("Wissen", () => sd_knowledge(frm));
	if (closed) {
		frm.add_custom_button("Wieder öffnen", run(() => set_status(frm.doc.sd_responsible ? "Zugewiesen" : "Neu")));
	} else {
		const close = () => {
			const open = (frm.sd?.children || []).filter((t) => t.sd_status !== "Geschlossen").length;
			if (!open) return run(() => set_status("Geschlossen"))();
			frappe.confirm(
				`Auch ${open === 1 ? "das verknüpfte Ticket" : `die ${open} verknüpften Tickets`} schließen?`,
				run(() => set_status("Geschlossen", 1)),
				run(() => set_status("Geschlossen"))
			);
		};
		frm.add_custom_button("Schließen", () => {
			const steps = (frm.doc.sd_checklist || []).filter((r) => !r.done).length;
			if (!steps) return close();
			frappe.confirm(`Auf der Checkliste ${steps === 1 ? "ist ein Schritt" : `sind ${steps} Schritte`} offen. Trotzdem schließen?`, close);
		});
	}

	if (!closed) {
		if (frm.doc.sd_approval !== "Freigegeben") {
			frm.add_custom_button("Freigabe beim Kunden einholen", () => sd_request_approval(frm), SD_GROUP);
		}
		if (pending) {
			frm.add_custom_button("Selbst freigeben", () => sd_decide(frm, true), SD_GROUP);
			frm.add_custom_button("Freigabe ablehnen", () => sd_decide(frm, false), SD_GROUP);
		}
		frm.add_custom_button("Checkliste einfügen", () => sd_add_checklist(frm), SD_GROUP);
		frm.add_custom_button(
			"Vor-Ort-Einsatz planen",
			() => frappe.new_doc("Servicedesk Appointment", { issue: frm.docname, technician: frm.doc.sd_responsible || frappe.session.user }),
			SD_GROUP
		);
		frm.add_custom_button("Zusammenführen", () => sd_merge(frm), SD_GROUP);
		if (frm.doc.sd_status !== "Wartet auf Kunde") {
			frm.add_custom_button("Auf Kunden warten", run(() => set_status("Wartet auf Kunde")), SD_GROUP);
		}
	}
	frm.add_custom_button("Als Wissensartikel speichern", () => sd_create_article(frm), SD_GROUP);
}

function sd_add_checklist(frm) {
	frappe.prompt(
		[
			{ fieldname: "checklist", fieldtype: "Link", options: "Servicedesk Checklist", label: "Vorlage" },
			{ fieldname: "text", fieldtype: "Data", label: "oder einzelner Schritt" },
		],
		async (values) => {
			if (!values.checklist && !values.text) return;
			if (frm.is_dirty()) await frm.save();
			await frappe.call("servicedesk.checklists.add", { issue: frm.docname, ...values });
			await sd_reload(frm);
		},
		"Checkliste einfügen",
		"Einfügen"
	);
}

function sd_render_checklist(frm) {
	const rows = frm.doc.sd_checklist || [];
	const box = frm.get_field("sd_checklist_html").$wrapper;
	const esc = frappe.utils.escape_html;
	box.html(
		rows
			.map(
				(r) => `<label class="sd-check"><input type="checkbox" data-row="${esc(r.name)}" ${r.done ? "checked" : ""}>
				<span class="${r.done ? "done" : ""}">${esc(r.text)}</span>${r.done_by ? `<small class="text-muted">${esc(frappe.user.full_name(r.done_by))}</small>` : ""}</label>`
			)
			.join("")
	);
	box.find("input").on("change", async (e) => {
		const row = rows.find((r) => r.name === e.target.dataset.row);
		const r = await frappe.call("servicedesk.checklists.tick", { issue: frm.docname, row: row.name, done: e.target.checked ? 1 : 0 });
		// Auch lokal nachtragen, sonst überschreibt das nächste Speichern den Haken
		Object.assign(row, r.message);
		sd_render_checklist(frm);
	});
}

function sd_merge(frm) {
	const dialog = new frappe.ui.Dialog({
		title: "Mit anderem Ticket zusammenführen",
		fields: [
			{
				fieldname: "target",
				fieldtype: "Link",
				options: "Issue",
				label: "Zielticket",
				reqd: 1,
				description: `Nachrichten, Dateien und Zeiten von ${frm.docname} wandern dorthin, ${frm.docname} wird geschlossen. Das lässt sich nicht rückgängig machen.`,
				get_query: () => ({ filters: { customer: frm.doc.customer, name: ["!=", frm.docname], sd_merged_into: ["is", "not set"] } }),
			},
		],
		primary_action_label: "Zusammenführen",
		primary_action: async ({ target }) => {
			if (frm.is_dirty()) await frm.save();
			const r = await frappe.call({ method: "servicedesk.merge.merge", args: { issue: frm.docname, target }, btn: dialog.get_primary_btn() });
			dialog.hide();
			frappe.set_route("Form", "Issue", r.message);
		},
	});
	dialog.show();
}

function sd_mail_warning(error) {
	if (!error) return;
	frappe.msgprint({
		title: "Im Portal sichtbar, aber keine E-Mail verschickt",
		message: frappe.utils.escape_html(error),
		indicator: "orange",
	});
}

function sd_request_approval(frm) {
	frappe.prompt(
		[
			{
				fieldname: "text",
				fieldtype: "Small Text",
				label: "Was soll der Kunde freigeben?",
				reqd: 1,
				default: frm.doc.sd_approval_text,
				description: "Zum Beispiel Umfang, Kosten, Termin und mögliche Ausfälle",
			},
		],
		async (values) => {
			if (frm.is_dirty()) await frm.save();
			const r = await frappe.call("servicedesk.api.tickets.request_approval", { issue: frm.docname, ...values });
			await sd_reload(frm);
			sd_mail_warning(r.message.email_error);
		},
		"Freigabe einholen",
		"Senden"
	);
}

function sd_decide(frm, approved, then) {
	frappe.prompt(
		[
			{
				fieldname: "note",
				fieldtype: "Small Text",
				label: approved ? "Anmerkung (optional)" : "Grund",
				reqd: approved ? 0 : 1,
				description: approved ? "Zum Beispiel: telefonisch vom Kunden bestätigt" : "",
			},
		],
		async (values) => {
			if (frm.is_dirty()) await frm.save();
			await frappe.call("servicedesk.api.tickets.decide", { issue: frm.docname, approved: approved ? 1 : 0, note: values.note });
			await sd_reload(frm);
			if (then) await then();
		},
		approved ? "Selbst freigeben" : "Freigabe ablehnen",
		approved ? (then ? "Freigeben und starten" : "Freigeben") : "Ablehnen"
	);
}

function sd_knowledge(frm) {
	const esc = frappe.utils.escape_html;
	const dialog = new frappe.ui.Dialog({
		title: "Wissensdatenbank",
		size: "large",
		fields: [
			{ fieldname: "text", fieldtype: "Data", label: "Suche", default: frm.doc.subject },
			{ fieldname: "results", fieldtype: "HTML" },
		],
		primary_action_label: "Suchen",
		primary_action: () => search(),
	});
	const box = dialog.get_field("results").$wrapper;
	async function search() {
		const { message: rows } = await frappe.call({
			method: "servicedesk.api.knowledge.search",
			args: { text: dialog.get_value("text") || "" },
			type: "GET",
		});
		box.html(
			rows.length
				? rows
						.map(
							(r) => `<div class="sd-article"><button class="btn btn-link" data-show="${esc(r.name)}">${esc(r.title)}</button>
							<small class="text-muted">${esc(r.tags || "")}</small>
							${r.obsidian ? `<a class="small" href="${esc(r.obsidian)}">In Obsidian öffnen</a>` : ""}<div class="sd-article-body" hidden></div></div>`
						)
						.join("")
				: `<p class="text-muted">Dazu gibt es noch keinen Artikel.</p>`
		);
		box.find("[data-show]").on("click", async (e) => {
			const body = $(e.currentTarget).siblings(".sd-article-body")[0];
			if (!body.innerHTML) {
				const r = await frappe.call({ method: "servicedesk.api.knowledge.preview", args: { name: e.currentTarget.dataset.show }, type: "GET" });
				body.innerHTML = r.message;
			}
			body.hidden = !body.hidden;
		});
	}
	dialog.show();
	search();
}

function sd_create_article(frm) {
	frappe.prompt(
		[{ fieldname: "title", fieldtype: "Data", label: "Titel", reqd: 1, default: frm.doc.subject }],
		async (values) => {
			const r = await frappe.call("servicedesk.api.knowledge.create_from_ticket", { issue: frm.docname, ...values });
			frappe.set_route("Form", "Servicedesk Article", r.message);
		},
		"Als Wissensartikel speichern",
		"Entwurf anlegen"
	);
}

function sd_reply(frm) {
	const files = (frm.attachments?.get_attachments() || []).map((f) => ({ label: frappe.utils.escape_html(f.file_name), value: f.name }));
	const email = frm.sd?.email;
	const linked = (frm.sd?.children || []).filter((t) => t.sd_status !== "Geschlossen").length;
	const dialog = new frappe.ui.Dialog({
		title: "Antwort an Kunden",
		size: "large",
		fields: [
			{
				fieldname: "block",
				fieldtype: "Link",
				options: "Servicedesk Text Block",
				label: "Textbaustein einfügen",
				change: async () => {
					const block = dialog.get_value("block");
					if (!block) return;
					const r = await frappe.call({ method: "servicedesk.api.tickets.render_text_block", args: { issue: frm.docname, block }, type: "GET" });
					const text = dialog.get_value("content") || "";
					dialog.set_value("content", (frappe.utils.html2text(text).trim() ? text : "") + r.message);
					dialog.set_value("block", "");
				},
			},
			{ fieldname: "content", fieldtype: "Text Editor", label: "Nachricht", reqd: 1 },
			{ fieldname: "files", fieldtype: "MultiCheck", label: "Anhänge des Tickets mitschicken", options: files, hidden: !files.length },
			{
				fieldname: "send_email",
				fieldtype: "Check",
				label: email ? `Auch per E-Mail senden an ${frappe.utils.escape_html(email)}` : "Auch per E-Mail senden",
				default: email ? 1 : 0,
				read_only: email ? 0 : 1,
				description: email ? "" : "Am Ticket ist keine E-Mail-Adresse des Kunden hinterlegt.",
			},
			{ fieldname: "linked", fieldtype: "Check", label: `Auch an ${linked} verknüpfte Tickets senden`, default: 0, hidden: !linked },
			{
				fieldname: "after",
				fieldtype: "Select",
				label: "Danach",
				options: ["Status beibehalten", "Auf Kunden warten", "Ticket schließen"],
				default: "Status beibehalten",
			},
		],
		primary_action_label: "Senden",
		primary_action: async ({ after, block, ...values }) => {
			const r = await frappe.call({
				method: "servicedesk.api.tickets.reply",
				args: {
					...values,
					files: values.files || [],
					close: after === "Ticket schließen" ? 1 : 0,
					wait: after === "Auf Kunden warten" ? 1 : 0,
					issue: frm.docname,
				},
				btn: dialog.get_primary_btn(),
			});
			dialog.hide();
			await sd_reload(frm);
			sd_mail_warning(r.message.email_error);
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
			<td class="text-right">${format_number(r.contract_hours || 0, null, 2)}</td>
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
		${rows.length ? `<div class="table-responsive"><table class="table table-sm"><thead><tr><th>Von</th><th>Bis</th><th>Bearbeiter</th><th>Leistung</th><th class="text-right">Stunden</th><th class="text-right">Im Vertrag</th><th class="text-right">Verrechenbar</th><th>Timesheet</th><th></th></tr></thead><tbody>${body}</tbody></table></div>` : `<p class="text-muted">Noch keine Zeit erfasst.</p>`}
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
