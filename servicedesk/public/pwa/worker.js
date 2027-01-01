// Speichert bewusst nur die Offline-Seite. Tickets bleiben auf dem Server, nicht auf dem Gerät.
const CACHE = "servicedesk-1";
const OFFLINE = "/assets/servicedesk/pwa/offline.html";

self.addEventListener("install", (event) => {
	event.waitUntil(caches.open(CACHE).then((cache) => cache.add(new Request(OFFLINE, { cache: "reload" }))));
	self.skipWaiting();
});

self.addEventListener("activate", (event) => {
	event.waitUntil(
		(async () => {
			for (const key of await caches.keys()) if (key.startsWith("servicedesk-") && key !== CACHE) await caches.delete(key);
			await self.clients.claim();
		})()
	);
});

self.addEventListener("fetch", (event) => {
	if (event.request.mode !== "navigate") return;
	event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE)));
});
