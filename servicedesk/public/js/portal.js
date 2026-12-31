(() => {
	const api = "/api/method/servicedesk.api.portal.";

	async function post(method, body) {
		const isForm = body instanceof FormData;
		const headers = { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token };
		if (!isForm) headers["Content-Type"] = "application/json";
		const response = await fetch(api + method, {
			method: "POST",
			headers,
			body: isForm ? body : JSON.stringify(body),
		});
		const data = await response.json().catch(() => ({}));
		if (!response.ok) throw new Error(readError(data));
		return data.message;
	}

	function readError(data) {
		try {
			const message = JSON.parse(JSON.parse(data._server_messages)[0]).message;
			return new DOMParser().parseFromString(message, "text/html").body.textContent;
		} catch {
			return "Das hat nicht geklappt. Bitte versuchen Sie es noch einmal.";
		}
	}

	async function uploadAll(files, ticket, communication) {
		const failed = [];
		for (const file of files) {
			const form = new FormData();
			form.append("ticket", ticket);
			if (communication) form.append("communication", communication);
			form.append("file", file, file.name);
			try {
				await post("upload", form);
			} catch (e) {
				failed.push(`${file.name}: ${e.message}`);
			}
		}
		return failed;
	}

	function bind(form, submit) {
		form.addEventListener("submit", async (event) => {
			event.preventDefault();
			const button = form.querySelector("[type=submit]");
			const error = form.querySelector(".sdp-error");
			error.hidden = true;
			button.disabled = true;
			try {
				await submit(form);
			} catch (e) {
				error.textContent = e.message;
				error.hidden = false;
				button.disabled = false;
			}
		});
	}

	function finish(url, failed) {
		if (failed.length) alert(`Gespeichert, aber diese Dateien fehlen:\n${failed.join("\n")}`);
		window.location.assign(url);
	}

	const create = document.getElementById("sdp-new");
	if (create) {
		const customer = create.elements.customer;
		const device = create.elements.device;
		if (customer && device) {
			const all = [...device.options];
			const filter = () => {
				device.replaceChildren(...all.filter((o) => !o.value || o.dataset.customer === customer.value));
				device.value = "";
			};
			customer.addEventListener("change", filter);
			filter();
		}
		bind(create, async (form) => {
			const values = Object.fromEntries(new FormData(form));
			delete values.files;
			const name = await post("create_ticket", values);
			finish(`/servicedesk/ticket?name=${encodeURIComponent(name)}`, await uploadAll(form.elements.files.files, name));
		});
	}

	const approval = document.getElementById("sdp-approval");
	if (approval) {
		let choice = "1";
		approval.querySelectorAll("[type=submit]").forEach((b) => b.addEventListener("click", () => (choice = b.value)));
		bind(approval, async (form) => {
			const ticket = form.closest("[data-ticket]").dataset.ticket;
			await post("decide", { ticket, approved: Number(choice), note: form.elements.note.value });
			window.location.reload();
		});
	}

	const booking = document.getElementById("sdp-booking");
	if (booking) {
		bind(booking, async (form) => {
			const ticket = form.closest("[data-ticket]").dataset.ticket;
			await post("book_appointment", { ...Object.fromEntries(new FormData(form)), ticket });
			window.location.assign(`/servicedesk/ticket?name=${encodeURIComponent(ticket)}`);
		});
	}

	const cancel = document.getElementById("sdp-cancel");
	cancel?.addEventListener("click", async () => {
		if (!confirm("Vor-Ort-Termin wirklich absagen?")) return;
		cancel.disabled = true;
		try {
			await post("cancel_appointment", { ticket: cancel.closest("[data-ticket]").dataset.ticket });
			window.location.reload();
		} catch (e) {
			alert(e.message);
			cancel.disabled = false;
		}
	});

	const reply = document.getElementById("sdp-reply");
	if (reply) {
		const ticket = reply.closest("[data-ticket]").dataset.ticket;
		bind(reply, async (form) => {
			const comm = await post("reply", { ticket, message: form.elements.message.value });
			finish(window.location.href, await uploadAll(form.elements.files.files, ticket, comm));
		});
		document.getElementById("sdp-close")?.addEventListener("click", async () => {
			if (!confirm("Ticket schließen? Sie können es mit einer Antwort jederzeit wieder öffnen.")) return;
			try {
				await post("close", { ticket });
				window.location.reload();
			} catch (e) {
				const error = reply.querySelector(".sdp-error");
				error.textContent = e.message;
				error.hidden = false;
			}
		});
	}
})();
