// Technikeransicht fürs Handy. Adressen: # Liste, #neu, #t/<Ticketnummer>
(() => {
	const ME = document.body.dataset.me;
	const view = document.getElementById("view");
	const clock = document.getElementById("clock");
	const list = { view: "meine", search: "" };
	let running = null;
	let shown = 0;

	// --- Hilfen ---

	// Text landet immer über textContent im Dokument. Nur "html" nimmt auf dem Server gesäubertes HTML an.
	function h(tag, props = {}, ...children) {
		const el = document.createElement(tag);
		for (const [key, value] of Object.entries(props || {})) {
			if (value === undefined || value === null || value === false) continue;
			if (key === "html") el.innerHTML = value;
			else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
			else el.setAttribute(key, value === true ? "" : value);
		}
		el.append(...children.flat().filter((c) => c !== undefined && c !== null && c !== false && c !== ""));
		return el;
	}

	const render = (...children) => view.replaceChildren(...h("div", {}, ...children).childNodes);

	async function call(method, args = {}, type = "GET") {
		const options = { method: type, headers: { Accept: "application/json" } };
		let url = `/api/method/${method}`;
		if (type === "GET") url += `?${new URLSearchParams(args)}`;
		else {
			options.headers["X-Frappe-CSRF-Token"] = frappe.csrf_token;
			if (args instanceof FormData) options.body = args;
			else {
				options.headers["Content-Type"] = "application/json";
				options.body = JSON.stringify(args);
			}
		}
		let response;
		try {
			response = await fetch(url, options);
		} catch {
			throw new Error("Keine Verbindung. Bitte noch einmal versuchen, sobald Sie wieder Netz haben.");
		}
		const data = await response.json().catch(() => ({}));
		if (response.ok) return data.message;
		const guest = !/(^|; )user_id=(?!Guest)/.test(document.cookie);
		if (response.status === 401 || guest || data.exc_type === "CSRFTokenError") {
			throw new Error("Die Anmeldung ist abgelaufen. Bitte die App neu öffnen.");
		}
		throw new Error(readError(data));
	}
	const post = (method, args) => call(method, args, "POST");

	function readError(data) {
		try {
			const message = JSON.parse(JSON.parse(data._server_messages)[0]).message;
			return new DOMParser().parseFromString(message, "text/html").body.textContent;
		} catch {
			return "Das hat nicht geklappt. Bitte noch einmal versuchen.";
		}
	}

	let toastTimer;
	function toast(text, bad) {
		const box = document.getElementById("toast");
		box.textContent = text;
		box.className = bad ? "show bad" : "show";
		clearTimeout(toastTimer);
		toastTimer = setTimeout(() => (box.className = ""), bad ? 7000 : 3000);
	}

	// Sperrt den Knopf, solange die Aktion läuft, und meldet Fehler
	const act = (action) => async (event) => {
		event?.preventDefault();
		const button = event?.submitter || event?.currentTarget;
		if (button) button.disabled = true;
		try {
			await action(event);
		} catch (e) {
			toast(e.message, true);
		} finally {
			if (button) button.disabled = false;
		}
	};

	// Serverzeiten ohne Umrechnung anzeigen, sie sind schon in der Zeitzone von ERPNext
	const when = (value) => {
		const [, y, m, d, time] = /^(\d+)-(\d+)-(\d+)[ T](\d+:\d+)/.exec(value) || [];
		return y ? `${d}.${m}.${y} ${time}` : "";
	};
	const hours = (value) => `${Number(value || 0).toFixed(2).replace(".", ",")} h`;
	const status = (value) => h("span", { class: "status", "data-status": value }, value);
	const field = (label, input) => h("label", {}, label, input);
	const maps = (address) => `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(address.replace(/\s+/g, " "))}`;
	const phone = (number) => `tel:${number.replace(/[^\d+]/g, "")}`;

	// --- Uhr ---

	function setClock(entry) {
		running = entry && { ...entry, started: Date.now() - entry.elapsed * 1000 };
		clock.hidden = !running;
		if (!running) return clock.replaceChildren();
		clock.replaceChildren(
			h("strong", {}),
			h("a", { href: `#t/${encodeURIComponent(running.issue)}` }, running.subject || running.issue),
			h("button", { type: "button", onclick: act(stopClock) }, "Stoppen")
		);
		tick();
	}

	function tick() {
		if (!running) return;
		const s = Math.max(0, Math.floor((Date.now() - running.started) / 1000));
		const pad = (n) => String(n).padStart(2, "0");
		clock.querySelector("strong").textContent = `${Math.floor(s / 3600)}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}`;
	}
	setInterval(tick, 1000);

	const loadClock = async () => setClock(await call("servicedesk.api.timer.active"));

	async function stopClock() {
		const entry = await post("servicedesk.api.timer.stop");
		setClock(null);
		await describe(entry);
		await refresh();
	}

	function describe(entry) {
		const text = h("textarea", { rows: 4, placeholder: "Erscheint auf dem Timesheet und in der Kundenauswertung" }, entry.description || "");
		const billable = h("input", { type: "checkbox", checked: Boolean(entry.is_billable) });
		const dialog = h("dialog", {},
			h("form", { onsubmit: act(async () => {
				const saved = await post("servicedesk.api.timer.save_entry", {
					issue: entry.issue,
					name: entry.name,
					description: text.value,
					activity_type: entry.activity_type,
					is_billable: billable.checked ? 1 : 0,
				});
				dialog.close();
				if (saved.sync_error) toast(`Zeit gespeichert, aber nicht im Timesheet: ${saved.sync_error}`, true);
				else toast("Zeit gespeichert");
			}) },
				h("h2", {}, `Uhr gestoppt nach ${hours(entry.hours)}`),
				field("Was wurde gemacht?", text),
				h("label", { class: "check" }, billable, "Verrechenbar"),
				h("div", { class: "row" },
					h("button", { class: "main" }, "Speichern"),
					h("button", { type: "button", onclick: () => dialog.close() }, "Später ergänzen"))));
		document.body.append(dialog);
		dialog.showModal();
		return new Promise((resolve) => dialog.addEventListener("close", () => {
			dialog.remove();
			resolve();
		}));
	}

	// --- Liste ---

	const TABS = [["meine", "Meine"], ["frei", "Frei"], ["alle", "Alle offenen"]];
	const EMPTY = { meine: "Ihnen ist kein offenes Ticket zugewiesen.", frei: "Alle offenen Tickets haben einen Verantwortlichen.", alle: "Es gibt keine offenen Tickets." };

	async function showList(turn) {
		const data = await call("servicedesk.api.mobile.tickets", { view: list.view, search: list.search });
		if (turn !== shown) return;
		const rows = h("ul", { class: "list" }, data.tickets.map(ticketRow));
		const more = h("button", { type: "button", class: "wide", hidden: !data.more, onclick: act(async () => {
			const next = await call("servicedesk.api.mobile.tickets", { view: list.view, search: list.search, start: rows.children.length });
			rows.append(...next.tickets.map(ticketRow));
			more.hidden = !next.more;
		}) }, "Weitere anzeigen");
		const search = h("input", { type: "search", value: list.search, placeholder: "Alle Tickets durchsuchen", "aria-label": "Alle Tickets durchsuchen", enterkeyhint: "search" });
		render(
			h("header", {},
				h("h1", {}, "Tickets"),
				h("form", { role: "search", onsubmit: act(async () => {
					list.search = search.value.trim();
					search.blur();
					await refresh();
				}) }, search),
				!list.search && h("div", { class: "tabs" }, TABS.map(([key, label]) =>
					h("button", { type: "button", "aria-pressed": String(list.view === key), onclick: act(async () => {
						list.view = key;
						await refresh();
					}) }, label))),
				list.search && h("button", { type: "button", onclick: act(async () => {
					list.search = "";
					await refresh();
				}) }, "Suche beenden")),
			data.visits.length ? h("section", {}, h("h2", {}, "Nächste Einsätze"), data.visits.map(visitCard)) : "",
			data.tickets.length ? rows : h("p", { class: "empty" }, list.search ? `Nichts zu „${list.search}“ gefunden.` : EMPTY[list.view]),
			more
		);
	}

	const ticketRow = (t) => h("li", {}, h("a", { href: `#t/${encodeURIComponent(t.name)}` },
		h("strong", {}, t.subject),
		h("small", {}, [t.customer_name || "ohne Kunde", t.issue_type, t.sd_responsible === ME ? "" : t.responsible_name].filter(Boolean).join(" · ")),
		h("span", { class: "tags" }, status(t.sd_status), t.overdue && h("span", { class: "late" }, "Überfällig"), h("small", {}, when(t.modified)))));

	const visitCard = (v) => h("div", { class: "visit" },
		h("a", { href: `#t/${encodeURIComponent(v.issue)}` }, h("strong", {}, when(v.starts_on)), ` ${v.subject || v.issue}`),
		v.address && h("a", { href: maps(v.address), target: "_blank", rel: "noopener" }, v.address),
		v.phone && h("a", { href: phone(v.phone) }, v.phone));

	// --- Ticket ---

	async function showTicket(turn, name) {
		const t = await call("servicedesk.api.mobile.ticket", { name });
		if (turn !== shown) return;
		const todo = (method, args, done) => act(async () => {
			await post(method, { issue: t.name, ...args });
			if (done) toast(done);
			await refresh();
		});
		const closed = t.sd_status === t.closed;
		const states = h("select", { onchange: async (event) => {
			const value = event.target.value;
			if (value === t.closed && !confirm("Ticket schließen?")) return (event.target.value = t.sd_status);
			await todo("servicedesk.api.tickets.set_status", { status: value }, "Status geändert")({ preventDefault() {}, currentTarget: event.target });
			if (states.isConnected) states.value = t.sd_status;
		} }, t.states.map((s) => h("option", { value: s, selected: s === t.sd_status }, s)));

		render(
			h("header", {},
				h("a", { href: "#", class: "back" }, "Tickets"),
				h("h1", {}, t.subject),
				h("p", { class: "meta" }, [t.name, t.issue_type, t.priority && `Priorität ${t.priority}`, when(t.creation)].filter(Boolean).join(" · ")),
				h("p", {}, status(t.sd_status), ` ${t.responsible_name || "noch niemandem zugewiesen"}`)),
			t.can_write && h("div", { class: "row" },
				!closed && running?.issue !== t.name && h("button", { type: "button", class: "main", onclick: act(async () => {
					setClock(await post("servicedesk.api.timer.start", { issue: t.name }));
					await refresh();
				}) }, "Jetzt bearbeiten"),
				!closed && t.sd_responsible !== ME && h("button", { type: "button", onclick: todo("servicedesk.api.tickets.take", {}, "Ticket übernommen") }, "Übernehmen"),
				field("Status", states)),
			t.sd_merged_into && h("p", { class: "notice" }, "Zusammengeführt mit ", h("a", { href: `#t/${encodeURIComponent(t.sd_merged_into)}` }, t.sd_merged_into)),
			t.sd_approval && h("section", { class: "notice" }, h("strong", {}, `Freigabe: ${t.sd_approval}`), t.sd_approval_text && h("p", { class: "pre" }, t.sd_approval_text),
				t.can_write && t.sd_approval === "Ausstehend" && h("button", { type: "button", onclick: todo("servicedesk.api.tickets.decide", { approved: 1 }, "Freigegeben") }, "Selbst freigeben")),
			h("section", { class: "facts" },
				h("div", {}, h("small", {}, "Kunde"), t.customer_name || t.customer || "nicht zugeordnet", t.contact.name && h("br"), t.contact.name),
				t.contact.phone && h("a", { href: phone(t.contact.phone) }, h("small", {}, "Anrufen"), t.contact.phone),
				t.contact.email && h("a", { href: `mailto:${t.contact.email}` }, h("small", {}, "E-Mail"), t.contact.email),
				t.device && h("div", {}, h("small", {}, "Gerät"), [t.device.hostname, t.device.status, t.device.logged_in_user, t.device.operating_system].filter(Boolean).join(" · "))),
			t.checklist.length ? h("section", {}, h("h2", {}, "Checkliste"), t.checklist.map((row) => checkRow(t, row))) : "",
			h("section", {}, h("h2", {}, "Verlauf"), t.messages.length ? t.messages.map(message) : h("p", { class: "meta" }, "Noch keine Nachrichten.")),
			t.files.length ? h("section", {}, h("h2", {}, "Dateien"), links(t.files)) : "",
			t.can_write && !t.sd_merged_into && composer(t),
			t.times.length ? h("section", {}, h("h2", {}, "Zeiten"), h("ul", { class: "times" }, t.times.map((e) =>
				h("li", {}, h("strong", {}, e.to_time ? hours(e.hours) : "läuft"), h("span", {}, e.description || "ohne Beschreibung", h("small", {}, `${when(e.from_time)} · ${e.user_name}`)))))) : "",
			h("p", {}, h("a", { href: `/app/issue/${encodeURIComponent(t.name)}` }, "In ERPNext öffnen"))
		);
	}

	const checkRow = (t, row) => h("label", { class: "check" },
		h("input", { type: "checkbox", checked: Boolean(row.done), disabled: !t.can_write, onchange: async (event) => {
			const box = event.target;
			box.disabled = true;
			try {
				await post("servicedesk.checklists.tick", { issue: t.name, row: row.name, done: box.checked ? 1 : 0 });
			} catch (e) {
				box.checked = !box.checked;
				toast(e.message, true);
			}
			box.disabled = false;
		} }), row.text);

	const links = (files) => h("div", { class: "files" }, files.map((f) => h("a", { href: f.url, target: "_blank", rel: "noopener" }, f.file_name)));

	const message = (m) => h("article", { class: m.kind },
		h("header", {}, h("strong", {}, m.author || ""), h("small", {}, m.kind === "intern" ? "Interne Notiz · " : "", when(m.creation))),
		h("div", { class: "content", html: m.content }),
		m.files.length ? links(m.files) : "");

	function composer(t) {
		const text = h("textarea", { rows: 4, name: "text" });
		const files = h("input", { type: "file", multiple: true });
		const mail = h("input", { type: "checkbox", checked: Boolean(t.contact.email) && !t.sd_internal });
		const after = h("select", {}, [["", "Status lassen"], ["wait", "Auf Kunde warten"], ["close", "Ticket schließen"]].map(([v, l]) => h("option", { value: v }, l)));
		const kinds = { kunde: "An Kunden", intern: "Interne Notiz" };
		const start = t.sd_internal ? "intern" : "kunde";
		const forCustomer = h("div", { class: "row", hidden: start === "intern" }, h("label", { class: "check" }, mail, "Auch per E-Mail"), field("Danach", after));
		const send = h("button", { class: "main" }, "Senden");
		const pick = h("div", { class: "tabs" }, Object.entries(kinds).map(([key, label]) => h("label", {},
			h("input", { type: "radio", name: "kind", value: key, checked: key === start, onchange: () => {
				forCustomer.hidden = key === "intern";
				send.textContent = key === "intern" ? "Notiz speichern" : "Senden";
			} }), h("span", {}, label))));
		if (start === "intern") send.textContent = "Notiz speichern";
		// Schlägt das Senden nach dem Hochladen fehl, sollen die Dateien nicht doppelt am Ticket landen
		const uploaded = new Map();
		const form = h("form", { class: "composer", onsubmit: act(async () => {
			const internal = form.elements.kind.value === "intern";
			if (!text.value.trim() && !(internal && files.files.length)) throw new Error("Bitte zuerst einen Text schreiben.");
			for (const file of files.files) {
				if (uploaded.has(file)) continue;
				const body = new FormData();
				body.append("file", file, file.name);
				body.append("is_private", "1");
				body.append("doctype", "Issue");
				body.append("docname", t.name);
				uploaded.set(file, (await post("upload_file", body)).name);
			}
			if (internal) {
				if (text.value.trim()) await post("servicedesk.api.mobile.note", { issue: t.name, text: text.value });
				toast("Notiz gespeichert");
			} else {
				const content = h("p", {});
				text.value.trim().split("\n").forEach((line, i) => content.append(...(i ? [h("br"), line] : [line])));
				const result = await post("servicedesk.api.tickets.reply", {
					issue: t.name,
					content: content.outerHTML,
					send_email: mail.checked ? 1 : 0,
					files: [...files.files].map((f) => uploaded.get(f)),
					wait: after.value === "wait" ? 1 : 0,
					close: after.value === "close" ? 1 : 0,
				});
				if (result.email_error) toast(`Im Portal sichtbar, aber keine E-Mail: ${result.email_error}`, true);
				else toast("Antwort gesendet");
			}
			text.value = "";
			await loadClock();
			await refresh();
		}) }, h("h2", {}, "Antworten"), pick, field("Text", text), field("Fotos und Dateien", files), forCustomer, send);
		return form;
	}

	// --- Neues Ticket ---

	async function showNew(turn) {
		const data = await call("servicedesk.api.mobile.options");
		if (turn !== shown) return;
		let customer = null;
		const results = h("div", { class: "results" });
		let wait;
		const search = h("input", { type: "search", autocomplete: "off", placeholder: "Name eingeben", oninput: () => {
			customer = null;
			clearTimeout(wait);
			wait = setTimeout(async () => {
				const query = search.value.trim();
				if (query.length < 2) return results.replaceChildren();
				try {
					const found = await call("servicedesk.api.mobile.customers", { search: query });
					if (query !== search.value.trim() || customer) return;
					results.replaceChildren(...(found.length ? found.map((c) => h("button", { type: "button", onclick: () => {
						customer = c.name;
						search.value = c.customer_name;
						results.replaceChildren();
					} }, c.customer_name)) : [h("small", {}, "Kein Kunde gefunden")]));
				} catch (e) {
					toast(e.message, true);
				}
			}, 300);
		} });
		const subject = h("input", { required: true, maxlength: 140 });
		const text = h("textarea", { rows: 5 });
		const choice = (items, empty) => h("select", {}, h("option", { value: "" }, empty), items.map((i) => h("option", { value: i }, i)));
		const type = choice(data.types, "Keine Angabe");
		const priority = choice(data.priorities, "Keine Angabe");
		const take = h("input", { type: "checkbox", checked: true });
		render(
			h("header", {}, h("h1", {}, "Neues Ticket")),
			h("form", { class: "composer", onsubmit: act(async () => {
				if (search.value.trim() && !customer) throw new Error("Bitte den Kunden aus der Liste antippen oder das Feld leeren.");
				const name = await post("servicedesk.api.mobile.create", {
					subject: subject.value, description: text.value, customer, issue_type: type.value, priority: priority.value, take: take.checked ? 1 : 0,
				});
				toast(`${name} angelegt`);
				location.hash = `t/${encodeURIComponent(name)}`;
			}) },
				field("Kunde", search), results, field("Betreff", subject), field("Beschreibung", text), field("Art", type), field("Priorität", priority),
				h("label", { class: "check" }, take, "Mir zuweisen"), h("button", { class: "main" }, "Ticket anlegen")));
	}

	// --- Navigation ---

	async function refresh() {
		const turn = ++shown;
		const hash = location.hash.slice(1);
		try {
			if (hash === "neu") await showNew(turn);
			else if (hash.startsWith("t/")) await showTicket(turn, decodeURIComponent(hash.slice(2)));
			else await showList(turn);
		} catch (e) {
			if (turn !== shown) return;
			render(h("div", { class: "empty" }, h("p", {}, e.message),
				h("button", { type: "button", onclick: () => location.reload() }, "Neu laden"), " ", h("a", { href: "#" }, "Zur Liste")));
		}
		for (const link of document.querySelectorAll("footer nav a")) {
			link.toggleAttribute("aria-current", link.getAttribute("href") === (hash === "neu" ? "#neu" : "#"));
		}
	}

	addEventListener("hashchange", async () => {
		render(h("p", { class: "empty" }, "Lädt …"));
		scrollTo(0, 0);
		await refresh();
		view.focus({ preventScroll: true });
	});
	// Nach dem Entsperren: Uhr und Liste auffrischen, ein angefangener Text im Ticket bleibt stehen
	document.addEventListener("visibilitychange", () => {
		if (document.hidden) return;
		loadClock().catch(() => {});
		if (!location.hash.slice(1) && !view.contains(document.activeElement)) refresh();
	});

	(async () => {
		await loadClock().catch(() => {});
		await refresh();
	})();
})();
