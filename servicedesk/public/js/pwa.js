// Gemeinsam für Kundenportal und Technikeransicht: Installation und Abmelden
(() => {
	navigator.serviceWorker?.register("/api/method/servicedesk.api.pwa.worker", { scope: "/servicedesk" }).catch(console.warn);

	for (const button of document.querySelectorAll("[data-sd-logout]")) {
		button.addEventListener("click", async () => {
			if (!confirm("Wirklich abmelden?")) return;
			await fetch("/api/method/logout", { method: "POST", headers: { "X-Frappe-CSRF-Token": frappe.csrf_token } });
			window.location.assign("/servicedesk/start");
		});
	}

	const DISMISSED = "servicedesk_app_hint";
	if (document.documentElement.classList.contains("sd-app") || localStorage.getItem(DISMISSED)) return;

	function hint(text, install) {
		if (document.querySelector(".sd-install")) return;
		const box = document.createElement("aside");
		box.className = "sd-install";
		box.append(Object.assign(document.createElement("span"), { textContent: text }));
		const add = (label, action) => {
			const button = Object.assign(document.createElement("button"), { type: "button", textContent: label });
			button.addEventListener("click", () => {
				box.remove();
				action();
			});
			box.append(button);
		};
		if (install) add("Installieren", install);
		add(install ? "Nein danke" : "Verstanden", () => localStorage.setItem(DISMISSED, "1"));
		document.body.append(box);
	}

	addEventListener("beforeinstallprompt", (event) => {
		event.preventDefault();
		hint("Servicedesk als App auf diesem Gerät?", () => event.prompt());
	});
	// Safari bietet keine Installation an, dort hilft nur die Anleitung
	const apple = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
	if (apple) hint("Als App nutzen: unten auf „Teilen“ tippen, dann „Zum Home-Bildschirm“.");
})();
