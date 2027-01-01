const { Plugin, PluginSettingTab, Setting, Notice, requestUrl, normalizePath } = require("obsidian");

const DEFAULTS = { url: "", folder: "Servicedesk", minutes: 10 };
const BATCH = 50;
// Mehr als so viele Löschungen auf einmal sehen nach einem fehlenden Ordner aus, nicht nach Absicht
const MAX_REMOVALS = 10;

module.exports = class ServicedeskWissen extends Plugin {
	async onload() {
		this.settings = Object.assign({}, DEFAULTS, await this.loadData());
		this.addSettingTab(new Tab(this.app, this));
		this.addCommand({ id: "sync", name: "Jetzt abgleichen", callback: () => this.run(true) });
		this.addCommand({
			id: "sync-removals",
			name: "Jetzt abgleichen und viele Löschungen übernehmen",
			callback: () => this.run(true, true),
		});
		this.addRibbonIcon("book-up", "Servicedesk Wissen abgleichen", () => this.run(true));
		this.schedule();
	}

	schedule() {
		window.clearInterval(this.timer);
		const minutes = Number(this.settings.minutes) || 0;
		if (minutes > 0) {
			this.timer = window.setInterval(() => this.run(false), minutes * 60000);
			this.registerInterval(this.timer);
		}
	}

	// Der Schlüssel bleibt auf diesem Gerät. In data.json würde er mit dem Vault in die Cloud wandern.
	get token() {
		return this.app.loadLocalStorage("servicedesk-token") || "";
	}

	set token(value) {
		this.app.saveLocalStorage("servicedesk-token", value.trim() || null);
	}

	async call(method, body = {}) {
		const response = await requestUrl({
			url: `${this.settings.url}/api/method/servicedesk.api.knowledge.${method}`,
			method: "POST",
			contentType: "application/json",
			headers: { Authorization: `token ${this.token}`, Accept: "application/json" },
			body: JSON.stringify(body),
			throw: false,
		});
		if (response.status === 401) {
			const [key, secret] = this.token.split(":");
			throw new Error(
				`ERPNext kennt diesen Schlüssel nicht (401). Eingetragen sind Schlüssel ${key.slice(0, 4)}… mit ${key.length} Zeichen und ein Geheimnis mit ${secret.length} Zeichen.`
			);
		}
		if (response.status === 403) throw new Error("Der Schlüssel stimmt, aber dem Benutzer fehlt die Rolle „Servicedesk Wissen“ (403).");
		if (response.status !== 200) throw new Error(`ERPNext antwortet mit HTTP ${response.status}.`);
		return response.json.message;
	}

	async run(manual, allowRemovals = false) {
		if (this.busy) return;
		if (!this.settings.url.startsWith("https://") || !this.token) {
			if (manual) new Notice("Bitte zuerst Adresse und Schlüssel in den Einstellungen eintragen.");
			return;
		}
		if (!/^[^\s:]+:[^\s:]+$/.test(this.token)) {
			if (manual) new Notice("Der Schlüssel hat nicht die Form Schlüssel:Geheimnis (ein Doppelpunkt, keine Leerzeichen).");
			return;
		}
		this.busy = true;
		try {
			const text = await this.sync(allowRemovals);
			if (manual || text.important) new Notice(text.message);
		} catch (e) {
			console.error("Servicedesk Wissen", e);
			if (manual) new Notice(`Abgleich fehlgeschlagen: ${e.message}`);
		} finally {
			this.busy = false;
		}
	}

	async sync(allowRemovals) {
		const folder = normalizePath(this.settings.folder || DEFAULTS.folder);
		const { known, new: fresh } = await this.call("manifest");
		const files = this.app.vault.getMarkdownFiles().filter((f) => f.path.startsWith(`${folder}/`));

		const changed = [];
		for (const file of files) {
			const note = await this.read(file);
			if (known[file.path] !== note.hash) changed.push(note);
		}
		let saved = 0;
		for (let i = 0; i < changed.length; i += BATCH) {
			saved += (await this.call("push", { notes: changed.slice(i, i + BATCH) })).saved;
		}

		const present = new Set(files.map((f) => f.path));
		const gone = Object.keys(known).filter((path) => !present.has(path));
		// Ist der Ordner leer oder noch nicht geladen, wird nichts entfernt
		const suspicious = gone.length > 0 && (!files.length || gone.length > MAX_REMOVALS);
		const removed = gone.length && (allowRemovals || !suspicious) ? await this.call("remove", { paths: gone }) : 0;

		const created = await this.pull(folder, fresh, present);
		let message = `Servicedesk Wissen: ${saved} übertragen, ${created} neu aus ERPNext, ${removed} entfernt`;
		const important = suspicious && !allowRemovals;
		if (important) {
			message += `. ${gone.length} Notizen fehlen hier und wurden in ERPNext behalten. Falls das Absicht ist: Befehl „… viele Löschungen übernehmen“.`;
		}
		return { message, important };
	}

	async read(file) {
		const raw = await this.app.vault.cachedRead(file);
		const cache = this.app.metadataCache.getFileCache(file) || {};
		const meta = cache.frontmatter || {};
		const end = cache.frontmatterPosition?.end.offset ?? 0;
		const tags = [].concat(meta.tags || meta.tag || []).map((t) => String(t).replace(/^#/, ""));
		const note = {
			path: file.path,
			title: String(meta.title || file.basename),
			tags,
			portal: meta.portal === true,
			content: raw.slice(end).trim(),
		};
		note.hash = await sha256(JSON.stringify([note.title, note.tags, note.portal, note.content]));
		return note;
	}

	// Artikel, die in ERPNext aus einem Ticket entstanden sind, bekommen hier ihre Notiz
	async pull(folder, fresh, present) {
		if (!fresh.length) return 0;
		const target = `${folder}/Aus Tickets`;
		for (const path of [folder, target]) {
			if (!this.app.vault.getAbstractFileByPath(path)) await this.app.vault.createFolder(path);
		}
		let count = 0;
		for (const article of fresh) {
			const base = article.title.replace(/[\\/:*?"<>|#^[\]]/g, " ").replace(/\s+/g, " ").trim().slice(0, 100) || article.name;
			let path = `${target}/${base}.md`;
			for (let n = 2; present.has(path) || this.app.vault.getAbstractFileByPath(path); n++) path = `${target}/${base} ${n}.md`;
			present.add(path);
			const tags = (article.tags || "").split(",").map((t) => t.trim().replace(/\s+/g, "-")).filter(Boolean);
			const front = [
				"---",
				`title: ${JSON.stringify(article.title)}`,
				`tags: ${JSON.stringify(tags)}`,
				`portal: ${Boolean(article.portal)}`,
				...(article.source_issue ? [`ticket: ${JSON.stringify(article.source_issue)}`] : []),
				"---",
				"",
			].join("\n");
			const content = (article.content || "").trim();
			await this.app.vault.create(path, `${front}\n${content}\n`);
			const note = { name: article.name, path, title: article.title, tags, portal: Boolean(article.portal), content };
			note.hash = await sha256(JSON.stringify([note.title, note.tags, note.portal, note.content]));
			await this.call("push", { notes: [note] });
			count++;
		}
		return count;
	}
};

async function sha256(text) {
	const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
	return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

class Tab extends PluginSettingTab {
	constructor(app, plugin) {
		super(app, plugin);
		this.plugin = plugin;
	}

	display() {
		const { containerEl: el, plugin } = this;
		el.empty();
		const save = async (key, value) => {
			plugin.settings[key] = value;
			await plugin.saveData(plugin.settings);
		};
		new Setting(el)
			.setName("ERPNext-Adresse")
			.setDesc("Mit https://, zum Beispiel https://erp.example.com")
			.addText((t) => t.setValue(plugin.settings.url).onChange((v) => save("url", v.trim().replace(/\/+$/, ""))));
		new Setting(el)
			.setName("API-Schlüssel")
			.setDesc("Form: Schlüssel:Geheimnis. Bleibt nur auf diesem Gerät und wird nicht mit dem Vault synchronisiert.")
			.addText((t) => {
				t.inputEl.type = "password";
				t.setValue(plugin.token).onChange((v) => (plugin.token = v));
			});
		new Setting(el)
			.setName("Ordner")
			.setDesc("Nur Notizen in diesem Ordner gehen an ERPNext. Alles andere im Vault bleibt hier.")
			.addText((t) => t.setValue(plugin.settings.folder).onChange((v) => save("folder", v.trim() || DEFAULTS.folder)));
		new Setting(el)
			.setName("Automatisch alle … Minuten")
			.setDesc("0 schaltet den automatischen Abgleich ab")
			.addText((t) =>
				t.setValue(String(plugin.settings.minutes)).onChange(async (v) => {
					await save("minutes", Math.max(0, parseInt(v, 10) || 0));
					plugin.schedule();
				})
			);
		new Setting(el).addButton((b) => b.setButtonText("Jetzt abgleichen").setCta().onClick(() => plugin.run(true)));
	}
}
