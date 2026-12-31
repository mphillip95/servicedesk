// Laufende Uhr, auf jeder Seite des Desks sichtbar
frappe.provide("servicedesk.timer");

Object.assign(servicedesk.timer, {
	current: null,

	format(seconds) {
		const pad = (n) => String(n).padStart(2, "0");
		return `${Math.floor(seconds / 3600)}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;
	},

	elapsed() {
		return Math.max(0, Math.floor((Date.now() - this.current.started) / 1000));
	},

	set(entry) {
		this.current = entry ? { ...entry, started: Date.now() - entry.elapsed * 1000 } : null;
		this.render();
		$(document).trigger("servicedesk_timer");
	},

	async load() {
		const r = await frappe.call({ method: "servicedesk.api.timer.active", type: "GET" });
		this.set(r.message);
	},

	async start(issue) {
		const r = await frappe.call({ method: "servicedesk.api.timer.start", args: { issue }, freeze: true });
		this.set(r.message);
	},

	async stop() {
		const r = await frappe.call({ method: "servicedesk.api.timer.stop", freeze: true });
		this.set(null);
		this.edit(r.message, "Uhr gestoppt: was wurde gemacht?");
		return r.message;
	},

	// Dialog zum Ergänzen, Korrigieren und Nachtragen
	edit(entry, title) {
		const saved = Boolean(entry.name);
		const dialog = new frappe.ui.Dialog({
			title: title || (saved ? "Zeiteintrag bearbeiten" : "Zeit nachtragen"),
			fields: [
				{ fieldname: "description", fieldtype: "Small Text", label: "Was wurde gemacht?", default: entry.description, description: "Erscheint auf dem Timesheet und in der Kundenauswertung" },
				{ fieldname: "activity_type", fieldtype: "Link", options: "Activity Type", label: "Tätigkeit", default: entry.activity_type },
				{ fieldname: "is_billable", fieldtype: "Check", label: "Verrechenbar", default: entry.is_billable ?? 1 },
				{ fieldtype: "Column Break" },
				{ fieldname: "from_time", fieldtype: "Datetime", label: "Von", reqd: 1, default: entry.from_time },
				{ fieldname: "to_time", fieldtype: "Datetime", label: "Bis", reqd: 1, default: entry.to_time },
			],
			primary_action_label: "Speichern",
			primary_action: async (values) => {
				const r = await frappe.call({
					method: "servicedesk.api.timer.save_entry",
					args: { ...values, issue: entry.issue, name: entry.name },
					btn: dialog.get_primary_btn(),
				});
				dialog.hide();
				this.report(r.message);
				$(document).trigger("servicedesk_timer");
			},
		});
		dialog.show();
	},

	report(entry) {
		if (entry.sync_error) {
			frappe.msgprint({
				title: "Zeit gespeichert, aber nicht im Timesheet",
				message: frappe.utils.escape_html(entry.sync_error),
				indicator: "orange",
			});
		} else {
			frappe.show_alert({ message: entry.timesheet ? `Gespeichert in ${entry.timesheet}` : "Gespeichert", indicator: "green" });
		}
	},

	render() {
		clearInterval(this.ticker);
		$(".sd-timer-bar").remove();
		if (!this.current) return;
		const { issue, subject } = this.current;
		const bar = $(`<div class="sd-timer-bar" role="status">
			<span class="sd-timer-clock"></span>
			<a class="sd-timer-issue"></a>
			<button class="btn btn-xs btn-danger">Stoppen</button>
		</div>`).appendTo(document.body);
		bar.find("a")
			.text(`${issue} ${subject || ""}`)
			.attr("href", frappe.utils.get_form_link("Issue", issue));
		bar.find("button").on("click", () => this.stop());
		const tick = () => this.current && $(".sd-timer-clock").text(this.format(this.elapsed()));
		tick();
		this.ticker = setInterval(tick, 1000);
	},
});

$(document).on("app_ready", () => {
	if (!frappe.model.can_read("Ticket Time Entry")) return;
	servicedesk.timer.load();
	frappe.realtime.on("servicedesk_timer", () => servicedesk.timer.load());
});
