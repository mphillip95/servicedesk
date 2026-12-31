// Prüft den Abgleich des Obsidian-Plugins gegen einen nachgebauten Vault und Server
const assert = require("node:assert");
const Module = require("node:module");
const path = require("node:path");

const server = { known: {}, fresh: [], calls: [], status: 200 };
const obsidian = {
	Plugin: class {}, PluginSettingTab: class {}, Setting: class {}, Notice: class {},
	normalizePath: (p) => p.replace(/\/+$/, ""),
	requestUrl: async ({ url, body, headers }) => {
		const method = url.split(".").pop();
		const data = JSON.parse(body);
		server.calls.push([method, data, headers]);
		let message;
		if (method === "manifest") message = { known: { ...server.known }, new: server.fresh };
		if (method === "push") {
			for (const n of data.notes) server.known[n.path] = n.hash;
			message = { saved: data.notes.length };
		}
		if (method === "remove") {
			for (const p of data.paths) delete server.known[p];
			message = data.paths.length;
		}
		return { status: server.status, json: { message } };
	},
};
const load = Module._load;
Module._load = (name, ...rest) => (name === "obsidian" ? obsidian : load(name, ...rest));
const Plugin = require(path.join(__dirname, "../../obsidian-plugin/servicedesk-wissen/main.js"));

const vault = {};
const plugin = new Plugin();
const parse = (raw) => {
	const m = raw.match(/^---\n([\s\S]*?)\n---\n/);
	if (!m) return {};
	const frontmatter = Object.fromEntries(m[1].split("\n").map((l) => [l.split(": ")[0], JSON.parse(l.slice(l.indexOf(": ") + 2))]));
	return { frontmatter, frontmatterPosition: { end: { offset: m[0].length - 1 } } };
};
plugin.settings = { url: "https://erp.example.com", folder: "Servicedesk", minutes: 0 };
plugin.app = {
	loadLocalStorage: () => "key:secret",
	vault: {
		getMarkdownFiles: () => Object.keys(vault).filter((p) => p.endsWith(".md")).map((p) => ({ path: p, basename: path.basename(p, ".md") })),
		cachedRead: async (f) => vault[f.path],
		getAbstractFileByPath: (p) => (p in vault ? {} : null),
		createFolder: async (p) => (vault[p] = null),
		create: async (p, text) => (vault[p] = text),
	},
	metadataCache: { getFileCache: (f) => parse(vault[f.path]) },
};
const pushed = () => server.calls.filter((c) => c[0] === "push").flatMap((c) => c[1].notes);
const reset = () => (server.calls = []);

(async () => {
	vault["Privat/Tagebuch.md"] = "geheim";
	vault["Servicedesk/VPN.md"] = '---\nportal: true\ntags: ["Netz"]\n---\nText';
	vault["Servicedesk/Server.md"] = "intern";
	await plugin.sync(false);
	assert.deepEqual(pushed().map((n) => [n.path, n.portal, n.content]), [["Servicedesk/VPN.md", true, "Text"], ["Servicedesk/Server.md", false, "intern"]]);
	assert(!JSON.stringify(server.calls).includes("geheim"), "Notizen außerhalb des Ordners dürfen nie übertragen werden");

	reset();
	await plugin.sync(false);
	assert.equal(pushed().length, 0, "Unverändertes wird nicht erneut übertragen");

	vault["Servicedesk/Server.md"] = "neu";
	server.fresh = [{ name: "ART-1", title: 'Drucker: "HP" geht/nicht', tags: "Drucker, HP Laser", portal: 0, content: "Lösung", source_issue: "ISS-1" }];
	await plugin.sync(false);
	const created = Object.keys(vault).find((p) => p.startsWith("Servicedesk/Aus Tickets/"));
	assert(created && !/[:"]/.test(created), created);
	assert.deepEqual(pushed().map((n) => n.name), [undefined, "ART-1"]);
	server.fresh = [];
	reset();
	await plugin.sync(false);
	assert.equal(pushed().length, 0, "Die neue Notiz hat hier wie dort dieselbe Prüfsumme");

	delete vault["Servicedesk/Server.md"];
	await plugin.sync(false);
	assert(!("Servicedesk/Server.md" in server.known), "Einzelne Löschung wird übernommen");

	const backup = { ...vault };
	for (const p of Object.keys(vault)) delete vault[p];
	const before = Object.keys(server.known).length;
	const result = await plugin.sync(false);
	assert(result.important && Object.keys(server.known).length === before, "Leerer Ordner löscht nichts");
	Object.assign(vault, backup);

	for (let i = 0; i < 11; i++) server.known[`Servicedesk/alt${i}.md`] = "x";
	await plugin.sync(false);
	assert("Servicedesk/alt0.md" in server.known, "Viele Löschungen brauchen den eigenen Befehl");
	await plugin.sync(true);
	assert(!("Servicedesk/alt0.md" in server.known));

	server.status = 403;
	await assert.rejects(plugin.sync(false), /Schlüssel/);
	console.log("Obsidian-Plugin: ok");
})().catch((e) => {
	console.error(e);
	process.exit(1);
});
