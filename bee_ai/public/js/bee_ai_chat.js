/* Bee AI chat UI: one component used by the floating panel and the full page (/app/bee-ai). */

frappe.provide("bee_ai");

(() => {
	const ICONS = {
		bee: '<svg viewBox="0 0 24 24"><path d="M12 2l1.9 4.6L18.8 7l-3.7 3.2L16.2 15 12 12.5 7.8 15l1.1-4.8L5.2 7l4.9-.4z"/><circle cx="12" cy="19" r="2.2"/></svg>',
		plus: '<svg viewBox="0 0 24 24"><path d="M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z"/></svg>',
		send: '<svg viewBox="0 0 24 24"><path d="M4 12l1.4 1.4L11 7.8V20h2V7.8l5.6 5.6L20 12l-8-8z"/></svg>',
		stop: '<svg viewBox="0 0 24 24"><rect x="7" y="7" width="10" height="10" rx="2"/></svg>',
		mic: '<svg viewBox="0 0 24 24"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5.3-3a5.3 5.3 0 0 1-10.6 0H5a7 7 0 0 0 6 6.9V21h2v-3.1a7 7 0 0 0 6-6.9z"/></svg>',
		close: '<svg viewBox="0 0 24 24"><path d="M19 6.4L17.6 5 12 10.6 6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12z"/></svg>',
		menu: '<svg viewBox="0 0 24 24"><path d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"/></svg>',
		history: '<svg viewBox="0 0 24 24"><path d="M13 3a9 9 0 0 0-9 9H1l4 4 4-4H6a7 7 0 1 1 2.05 4.95l-1.42 1.42A9 9 0 1 0 13 3zm-1 5v5l4.3 2.5.7-1.2-3.5-2.1V8z"/></svg>',
		expand: '<svg viewBox="0 0 24 24"><path d="M4 4h6v2H6v4H4zm10 0h6v6h-2V6h-4zM4 14h2v4h4v2H4zm14 0h2v6h-6v-2h4z"/></svg>',
		external: '<svg viewBox="0 0 24 24"><path d="M14 3h7v7h-2V6.4l-9.3 9.3-1.4-1.4L17.6 5H14zM5 5h6v2H5v12h12v-6h2v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/></svg>',
		copy: '<svg viewBox="0 0 24 24"><path d="M16 1H4a2 2 0 0 0-2 2v14h2V3h12zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11z"/></svg>',
		up: '<svg viewBox="0 0 24 24"><path d="M2 21h4V9H2zm20-11a2 2 0 0 0-2-2h-6.3l1-4.6v-.3a1.5 1.5 0 0 0-.5-1L13.2 1 6.6 7.6A2 2 0 0 0 6 9v10a2 2 0 0 0 2 2h9a2 2 0 0 0 1.8-1.2l3-7.1c.1-.2.2-.5.2-.7z"/></svg>',
		down: '<svg viewBox="0 0 24 24"><path d="M22 3h-4v12h4zM2 14a2 2 0 0 0 2 2h6.3l-1 4.6v.3a1.5 1.5 0 0 0 .5 1l1.1 1.1 6.6-6.6A2 2 0 0 0 18 15V5a2 2 0 0 0-2-2H7a2 2 0 0 0-1.8 1.2l-3 7.1c-.1.2-.2.5-.2.7z"/></svg>',
		speaker: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z"/></svg>',
		clip: '<svg viewBox="0 0 24 24"><path d="M16.5 6v11.5a4 4 0 0 1-8 0V5a2.5 2.5 0 0 1 5 0v10.5a1 1 0 0 1-2 0V6H10v9.5a2.5 2.5 0 0 0 5 0V5a4 4 0 0 0-8 0v12.5a5.5 5.5 0 0 0 11 0V6z"/></svg>',
		sheet: '<svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm4 18H6V4h7v5h5zM8 12h3v2H8zm5 0h3v2h-3zm-5 4h3v2H8zm5 0h3v2h-3z"/></svg>',
		star: '<svg viewBox="0 0 24 24"><path d="M12 17.27 18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z"/></svg>',
		bolt: '<svg viewBox="0 0 24 24"><path d="M7 2v11h3v9l7-12h-4l4-8z"/></svg>',
		cloudoff: '<svg viewBox="0 0 24 24"><path d="M19.35 10.04A7.49 7.49 0 0 0 12 4c-1.48 0-2.85.43-4.01 1.17l1.46 1.46A5.5 5.5 0 0 1 17.5 11v.5H19a2.5 2.5 0 0 1 1.1 4.75l1.45 1.45A4.5 4.5 0 0 0 19.35 10.04zM3 5.27l2.75 2.74C2.56 8.15 0 10.77 0 14a6 6 0 0 0 6 6h11.73l2 2L21 20.73 4.27 4 3 5.27zM7.73 10l8 8H6a4 4 0 0 1 0-8h1.73z"/></svg>',
		report: '<svg viewBox="0 0 24 24"><path d="M19 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zM9 17H7v-7h2zm4 0h-2V7h2zm4 0h-2v-4h2z"/></svg>',
		file: '<svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm-1 7V3.5L18.5 9z"/></svg>',
		download: '<svg viewBox="0 0 24 24"><path d="M5 20h14v-2H5zM19 9h-4V3H9v6H5l7 7z"/></svg>',
		trash: '<svg viewBox="0 0 24 24"><path d="M6 19a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V7H6zM19 4h-3.5l-1-1h-5l-1 1H5v2h14z"/></svg>',
		edit: '<svg viewBox="0 0 24 24"><path d="M3 17.3V21h3.8L17.8 9.9l-3.7-3.7zM20.7 7a1 1 0 0 0 0-1.4l-2.3-2.3a1 1 0 0 0-1.4 0l-1.8 1.8 3.7 3.7z"/></svg>',
		redo: '<svg viewBox="0 0 24 24"><path d="M17.65 6.35A8 8 0 1 0 19.73 14h-2.08A6 6 0 1 1 12 6a5.9 5.9 0 0 1 4.22 1.78L13 11h7V4z"/></svg>',
	};
	const ico = (n) => ICONS[n] || "";
	const esc = (v) => frappe.utils.escape_html(v === null || v === undefined ? "" : String(v));
	// Brand Colour (Bee AI Settings > Appearance) is the background behind the assistant logo:
	// the logo tile, the message avatar and the floating button. Charts have their own setting.
	function setLogoBackground(c) {
		c = (c || "").trim();
		if (/^#[0-9a-f]{3}([0-9a-f]{3})?$/i.test(c)) document.documentElement.style.setProperty("--bee-logo-bg", c);
	}
	const NUMERIC = ["Currency", "Float", "Int", "Percent", "Rating", "Duration"];

	const STARTERS = [
		{ title: __("Sales this month"), text: __("What are total sales this month compared to last month?") },
		{ title: __("Top customers"), text: __("Who are my top 5 customers by sales this fiscal year?") },
		{ title: __("Overdue invoices"), text: __("Show overdue sales invoices with outstanding amount") },
		{ title: __("Sales trend"), text: __("Show monthly sales for the last 6 months") },
	];

	/* ── Safe markdown (escape first, then a small subset) ─────────────── */

	function inline(s) {
		return s
			.replace(/`([^`]+)`/g, "<code>$1</code>")
			.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
			.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
			.replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/app\/)[^)\s]+)\)/g, (m, t, u) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`);
	}

	function markdown(text) {
		const src = esc(text || "").replace(/\r/g, "");
		const blocks = src.split(/```/);
		let html = "";
		blocks.forEach((block, i) => {
			if (i % 2 === 1) {
				html += `<pre><code>${block.replace(/^\w*\n/, "")}</code></pre>`;
				return;
			}
			const lines = block.split("\n");
			let list = null;
			let para = [];
			let table = [];
			const flushPara = () => {
				if (para.length) html += `<p>${inline(para.join("<br>"))}</p>`;
				para = [];
			};
			const flushList = () => {
				if (list) html += `<${list.type}>${list.items.map((li) => `<li>${inline(li)}</li>`).join("")}</${list.type}>`;
				list = null;
			};
			const flushTable = () => {
				if (table.length >= 2) {
					const rows = table.filter((r) => !/^\s*\|?\s*:?-{2,}/.test(r));
					const cells = (r) => r.replace(/^\s*\||\|\s*$/g, "").split("|").map((c) => inline(c.trim()));
					const head = cells(rows[0]);
					html += `<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows
						.slice(1)
						.map((r) => `<tr>${cells(r).map((c) => `<td>${c}</td>`).join("")}</tr>`)
						.join("")}</tbody></table>`;
				} else if (table.length) {
					para.push(...table);
				}
				table = [];
			};
			for (const line of lines) {
				const ul = line.match(/^\s*[-*•]\s+(.*)$/);
				const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
				const h = line.match(/^\s*#{1,6}\s+(.*)$/);
				if (/^\s*\|.*\|\s*$/.test(line)) {
					flushPara();
					flushList();
					table.push(line);
					continue;
				}
				flushTable();
				if (ul || ol) {
					flushPara();
					const type = ul ? "ul" : "ol";
					if (!list || list.type !== type) {
						flushList();
						list = { type, items: [] };
					}
					list.items.push((ul || ol)[1]);
				} else if (h) {
					flushPara();
					flushList();
					html += `<h4>${inline(h[1])}</h4>`;
				} else if (!line.trim()) {
					flushPara();
					flushList();
				} else {
					flushList();
					para.push(line);
				}
			}
			flushTable();
			flushPara();
			flushList();
		});
		return html;
	}

	function currency() {
		return (frappe.boot.sysdefaults && frappe.boot.sysdefaults.currency) || "";
	}

	function fmt(value, col) {
		if (value === null || value === undefined || value === "") return "";
		const ft = col.fieldtype;
		try {
			if (col.key === "docstatus") return esc({ 0: __("Draft"), 1: __("Submitted"), 2: __("Cancelled") }[value] ?? value);
			if (ft === "Currency") return esc(format_currency(value, currency()));
			if (ft === "Int") return esc(format_number(value, null, 0));
			if (ft === "Float" || ft === "Percent") return esc(format_number(value, null, 2)) + (ft === "Percent" ? "%" : "");
			if (ft === "Date") return esc(frappe.datetime.str_to_user(value));
			if (ft === "Datetime") return esc(frappe.datetime.str_to_user(value));
			if (ft === "Check") return value ? "✓" : "";
			if (ft === "Link" && col.options) {
				const url = `/app/${frappe.router.slug(col.options)}/${encodeURIComponent(value)}`;
				return `<a href="${url}" target="_blank" rel="noopener">${esc(value)}</a>`;
			}
		} catch (e) {
			/* fall through */
		}
		return esc(value);
	}

	function sessionGroup(modified) {
		const d = frappe.datetime.str_to_obj(modified);
		const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
		if (days <= 0) return __("Today");
		if (days === 1) return __("Yesterday");
		if (days < 7) return __("Previous 7 days");
		if (days < 30) return __("Previous 30 days");
		return __("Older");
	}

	/* ── Chat component ────────────────────────────────────────────────── */

	bee_ai.Chat = class Chat {
		constructor({ wrapper, mode = "page", on_close = null }) {
			this.$wrapper = $(wrapper);
			this.mode = mode;
			this.on_close = on_close;
			this.session = null;
			this.sessions = [];
			this.busy = false;
			this.boot = null;
			this.voiceQuestion = false;
			this.audio = null;
			this.make();
			this.load();
		}

		make() {
			const panel = this.mode === "panel";
			this.$wrapper.html(`
				<div class="bee-root bee-app">
					<aside class="bee-sidebar">
						<div class="bee-sidebar-top">
							<div class="bee-brand"><div class="bee-logo">${ico("bee")}</div><span class="bee-name">Bee AI</span></div>
							<button class="bee-new-chat">${ico("plus").replace("<svg", '<svg width="16" height="16"')} ${__("New chat")}</button>
							<input class="bee-search" placeholder="${__("Search chats")}">
						</div>
						<div class="bee-saved-wrap hidden"><div class="bee-session-group">${__("Saved questions")}</div><div class="bee-saved-list"></div></div>
						<div class="bee-session-list"></div>
						<div class="bee-sidebar-foot"><span class="bee-quota"></span><span class="bee-foot-links"><a class="bee-tg-link hidden" href="#" title="${__("Connect Telegram")}">${__("Telegram")}</a><a class="bee-dash-link hidden" href="/app/bee-ai-dashboard">${__("Dashboard")}</a><a class="bee-settings-link hidden" href="/app/bee-ai-settings">${__("Settings")}</a></span></div>
					</aside>
					<section class="bee-main">
						<header class="bee-topbar">
							<button class="bee-icon-btn bee-toggle-sidebar" title="${__("Chats")}">${ico(panel ? "history" : "menu")}</button>
							<div class="bee-topbar-title">${__("New chat")}</div>
							${panel ? `<button class="bee-icon-btn bee-new-top" title="${__("New chat")}">${ico("plus")}</button>
							<button class="bee-icon-btn bee-wide" title="${__("Wider")}">${ico("expand")}</button>
							<button class="bee-icon-btn bee-open-tab" title="${__("Open in new tab")}">${ico("external")}</button>
							<button class="bee-icon-btn bee-close" title="${__("Close")}">${ico("close")}</button>`
							: `<button class="bee-icon-btn bee-rename hidden" title="${__("Rename")}">${ico("edit")}</button>
							<button class="bee-icon-btn bee-delete hidden" title="${__("Delete chat")}">${ico("trash")}</button>`}
						</header>
						<div class="bee-scroll"><div class="bee-thread"></div></div>
						<div class="bee-composer-wrap">
							<div class="bee-attachment hidden"></div>
							<div class="bee-composer">
								<button class="bee-icon-btn bee-attach hidden" title="${__("Attach Excel, CSV or PDF")}">${ico("clip")}</button>
								<input type="file" class="bee-file-input hidden" accept=".xlsx,.xls,.csv,.pdf,.txt">
								<textarea class="bee-input" rows="1" placeholder="${__("Ask anything about your business…")}"></textarea>
								<button class="bee-lang hidden" title="${__("Voice language")}"></button>
								<button class="bee-icon-btn bee-mic hidden" title="${__("Speak")}">${ico("mic")}</button>
								<button class="bee-send" disabled title="${__("Send")}">${ico("send")}</button>
							</div>
							<div class="bee-hint"></div>
						</div>
					</section>
				</div>`);
			this.$ = (sel) => this.$wrapper.find(sel);
			this.bind();
		}

		bind() {
			const $input = this.$(".bee-input");
			$input.on("input", () => {
				const el = $input[0];
				el.style.height = "auto";
				el.style.height = Math.min(el.scrollHeight, 200) + "px";
				this.$(".bee-send").prop("disabled", !$input.val().trim() || this.busy);
			});
			$input.on("keydown", (e) => {
				if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
					e.preventDefault();
					this.submit();
				}
				if (e.key === "Escape" && this.mode === "panel" && this.on_close) this.on_close();
			});
			this.$(".bee-send").on("click", () => this.submit());
			this.$(".bee-new-chat, .bee-new-top").on("click", () => this.newChat());
			this.$(".bee-toggle-sidebar").on("click", () => this.$(".bee-sidebar").toggleClass("show"));
			this.$(".bee-close").on("click", () => this.on_close && this.on_close());
			this.$(".bee-wide").on("click", () => this.$wrapper.closest(".bee-panel").toggleClass("wide"));
			this.$(".bee-open-tab").on("click", () => window.open(`/app/bee-ai${this.session ? "/" + encodeURIComponent(this.session) : ""}`, "_blank"));
			this.$(".bee-rename").on("click", () => this.rename(this.session));
			this.$(".bee-delete").on("click", () => this.remove(this.session));
			this.$(".bee-mic").on("click", () => this.toggleMic());
			this.$(".bee-tg-link").on("click", (e) => {
				e.preventDefault();
				frappe.call("bee_ai.bots.get_telegram_link").then((r) => {
					const res = r.message || {};
					frappe.msgprint({
						title: __("Connect Telegram"),
						message: `<p>${res.linked ? __("Your Telegram is already connected. Use this link to connect another Telegram account instead.") : __("Open this link on the phone that has Telegram and press Start. The link works for 15 minutes.")}</p>
							<p><a class="btn btn-primary btn-sm" target="_blank" rel="noopener" href="${esc(res.url)}">${__("Open @{0} in Telegram", [esc(res.bot)])}</a></p>`,
					});
				});
			});
			this.$(".bee-attach").on("click", () => this.$(".bee-file-input").val("").trigger("click"));
			this.$(".bee-file-input").on("change", (e) => e.target.files[0] && this.upload(e.target.files[0]));
			this.$(".bee-attachment").on("click", ".bee-attachment-remove", () => this.clearAttachment());
			this.$(".bee-main")
				.on("dragover", (e) => {
					if (!this.boot || !this.boot.uploads) return;
					e.preventDefault();
					this.$(".bee-main").addClass("dropping");
				})
				.on("dragleave drop", (e) => {
					this.$(".bee-main").removeClass("dropping");
					if (e.type !== "drop" || !this.boot || !this.boot.uploads) return;
					e.preventDefault();
					const f = e.originalEvent.dataTransfer && e.originalEvent.dataTransfer.files[0];
					if (f) this.upload(f);
				});
			this.$(".bee-lang").on("click", () => {
				this.setVoiceLang(this.voiceLang() === "hi-IN" ? "en-IN" : "hi-IN");
			});
			this.$(".bee-search").on("input", frappe.utils.debounce(() => this.loadSessions(), 300));

			this.$(".bee-session-list").on("click", ".bee-session", (e) => {
				if ($(e.target).closest(".bee-session-actions").length) return;
				this.openSession($(e.currentTarget).data("name"));
			});
			this.$(".bee-session-list").on("click", ".bee-s-rename", (e) => this.rename($(e.currentTarget).closest(".bee-session").data("name")));
			this.$(".bee-session-list").on("click", ".bee-s-delete", (e) => this.remove($(e.currentTarget).closest(".bee-session").data("name")));

			const $thread = this.$(".bee-thread");
			$thread.on("click", ".bee-chip, .bee-starter", (e) => this.ask($(e.currentTarget).data("text")));
			$thread.on("click", ".bee-copy", (e) => {
				const text = $(e.currentTarget).closest(".bee-msg").data("text") || "";
				frappe.utils.copy_to_clipboard(text);
			});
			$thread.on("click", ".bee-react", (e) => this.react($(e.currentTarget)));
			$thread.on("click", ".bee-save-q", (e) => this.savePrompt($(e.currentTarget)));
			this.$(".bee-saved-list").on("click", ".bee-saved", (e) => {
				if ($(e.target).closest(".bee-saved-del").length) return;
				const $s = $(e.currentTarget);
				frappe.call({ method: "bee_ai.api.used_saved_prompt", args: { name: $s.data("name") } });
				this.$(".bee-sidebar").removeClass("show");
				this.ask($s.data("text"));
			});
			this.$(".bee-saved-list").on("click", ".bee-saved-del", (e) => {
				const name = $(e.currentTarget).closest(".bee-saved").data("name");
				frappe.call({ method: "bee_ai.api.delete_saved_prompt", args: { name } }).then(() => this.loadSaved());
			});
			$thread.on("click", ".bee-speak", (e) => this.speak($(e.currentTarget).closest(".bee-msg").data("text"), $(e.currentTarget)));
			$thread.on("click", ".bee-retry", (e) => this.ask($(e.currentTarget).data("text")));
			$thread.on("click", ".bee-tab", (e) => this.switchTab($(e.currentTarget)));
			$thread.on("click", ".bee-csv", (e) => this.exportCsv($(e.currentTarget).closest(".bee-card")));
			$thread.on("click", ".bee-save-report", (e) => this.saveReport($(e.currentTarget)));
			$thread.on("click", ".bee-pdf", (e) => window.open(`/api/method/bee_ai.reports.download?message=${encodeURIComponent($(e.currentTarget).data("msg"))}`));
			$thread.on("click", ".bee-confirm", (e) => this.confirmAction($(e.currentTarget), true));
			$thread.on("click", ".bee-cancel", (e) => this.confirmAction($(e.currentTarget), false));

			frappe.realtime.on("bee_ai_stream", (data) => {
				if (!this.busy || !data || !this.$pending || !this.boot.streaming) return;
				if (data.session && this.session && data.session !== this.session) return;
				this.showPartial(data.text || "");
			});

			frappe.realtime.on("bee_ai_progress", (data) => {
				if (!this.busy || !data) return;
				if (data.session && this.session && data.session !== this.session) return;
				this.$(".bee-thinking-text").text(data.text || __("Thinking…"));
			});
		}

		load() {
			frappe.call("bee_ai.api.get_boot").then((r) => {
				this.boot = r.message || {};
				this.$(".bee-name").text(this.boot.assistant_name);
				this.applyAppearance();
				if (!this.boot.allowed) {
					this.$(".bee-main").html(`<div class="bee-blocked"><div class="bee-logo" style="margin:0 auto 14px">${ico("bee")}</div>${esc(this.boot.reason)}</div>`);
					this.$(".bee-sidebar").hide();
					if (this.mode === "panel") {
						this.$(".bee-main").prepend(`<header class="bee-topbar"><div class="bee-topbar-title">${esc(this.boot.assistant_name)}</div><button class="bee-icon-btn bee-close">${ico("close")}</button></header>`);
						this.$(".bee-close").on("click", () => this.on_close && this.on_close());
					}
					return;
				}
				if (this.boot.voice_input && (window.SpeechRecognition || window.webkitSpeechRecognition)) {
					this.$(".bee-mic").removeClass("hidden");
					if (this.boot.voice_switch) this.setVoiceLang(this.voiceLang());
				}
				this.$(".bee-attach").toggleClass("hidden", !this.boot.uploads);
				if (this.boot.is_admin) this.$(".bee-settings-link, .bee-dash-link").removeClass("hidden");
				if (this.boot.telegram) this.$(".bee-tg-link").removeClass("hidden");
				this.updateQuota(this.boot.remaining_today);
				this.loadSessions();
				this.loadSaved();
				if (!this.session) this.showEmpty();
				if (this.pendingSession) this.openSession(this.pendingSession);
			});
		}

		applyAppearance() {
			const b = this.boot || {};
			setLogoBackground(b.brand_color);
			this.logoHtml = b.logo ? `<img src="${esc(b.logo)}" alt="">` : ico("bee");
			this.$(".bee-logo, .bee-avatar").html(this.logoHtml);
			// Bottom background image (Settings > Appearance), full page always, floating panel only if ticked.
			const bg = b.chat_background;
			const showBg = !!(bg && bg.url && (this.mode !== "panel" || bg.panel));
			const main = this.$(".bee-main").toggleClass("bee-has-bg", showBg)[0];
			if (main && showBg) {
				main.style.setProperty("--bee-chat-bg", `url("${encodeURI(bg.url)}")`);
				main.style.setProperty("--bee-chat-bg-opacity", bg.opacity);
			}
		}

		updateQuota(remaining) {
			if (remaining === null || remaining === undefined) {
				this.$(".bee-quota").text("");
				this.$(".bee-hint").text(__("{0} can make mistakes. Check important numbers.", [this.boot.assistant_name]));
				return;
			}
			this.$(".bee-quota").text(__("{0} questions left today", [remaining]));
			this.$(".bee-hint").text(__("{0} questions left today", [remaining]));
		}

		/* sessions */

		loadSaved() {
			if (!this.boot || !this.boot.saved_prompts) return;
			frappe.call("bee_ai.api.get_saved_prompts").then((r) => {
				this.saved = r.message || [];
				this.$(".bee-saved-wrap").toggleClass("hidden", !this.saved.length);
				this.$(".bee-saved-list").html(
					this.saved
						.map(
							(p) => `<div class="bee-session bee-saved" data-name="${esc(p.name)}" data-text="${esc(p.prompt)}" title="${esc(p.prompt)}">
							<span class="bee-saved-star">${ico("star")}</span><span class="bee-session-title">${esc(p.title)}</span>
							<span class="bee-session-actions"><button class="bee-icon-btn sm bee-saved-del" title="${__("Remove")}">${ico("close")}</button></span></div>`
						)
						.join("")
				);
				this.$(".bee-empty-saved").replaceWith(this.savedChips());
			});
		}

		savedChips() {
			if (!this.saved || !this.saved.length) return `<div class="bee-empty-saved"></div>`;
			return `<div class="bee-empty-saved"><div class="bee-empty-saved-title">${ico("star")} ${__("Your saved questions")}</div>
				<div class="bee-suggestions">${this.saved.slice(0, 6).map((p) => `<button class="bee-chip" data-text="${esc(p.prompt)}">${esc(p.title)}</button>`).join("")}</div></div>`;
		}

		savePrompt($btn) {
			const text = $btn.closest(".bee-msg").data("text");
			frappe.prompt(
				{ fieldname: "title", fieldtype: "Data", label: __("Short name"), reqd: 1, default: String(text).slice(0, 60) },
				(v) =>
					frappe.call({ method: "bee_ai.api.save_prompt", args: { prompt: text, title: v.title } }).then(() => {
						frappe.show_alert({ message: __("Saved. Find it in the sidebar."), indicator: "green" });
						$btn.addClass("on");
						this.loadSaved();
					}),
				__("Save this question"),
				__("Save")
			);
		}

		loadSessions() {
			frappe.call("bee_ai.api.get_sessions", { search: this.$(".bee-search").val() || null }).then((r) => {
				this.sessions = r.message || [];
				this.renderSessions();
			});
		}

		renderSessions() {
			const $list = this.$(".bee-session-list").empty();
			if (!this.sessions.length) {
				$list.html(`<div class="bee-session-group" style="text-transform:none">${__("No chats yet")}</div>`);
				return;
			}
			let last = null;
			this.sessions.forEach((s) => {
				const g = sessionGroup(s.modified);
				if (g !== last) {
					$list.append(`<div class="bee-session-group">${g}</div>`);
					last = g;
				}
				$list.append(`<div class="bee-session ${s.name === this.session ? "active" : ""}" data-name="${esc(s.name)}">
					<span class="bee-session-title">${esc(s.title || __("Chat"))}</span>
					<span class="bee-session-actions">
						<button class="bee-icon-btn sm bee-s-rename" title="${__("Rename")}">${ico("edit")}</button>
						<button class="bee-icon-btn sm bee-s-delete" title="${__("Delete")}">${ico("trash")}</button>
					</span></div>`);
			});
		}

		setSession(name, title) {
			this.session = name;
			this.$(".bee-topbar-title").text(title || __("New chat"));
			this.$(".bee-rename, .bee-delete").toggleClass("hidden", !name);
			this.$(".bee-session").removeClass("active");
			if (name) this.$(`.bee-session[data-name="${CSS.escape(name)}"]`).addClass("active");
			if (this.mode === "page") {
				const url = `/app/bee-ai${name ? "/" + encodeURIComponent(name) : ""}`;
				if (window.location.pathname !== url) window.history.replaceState(null, "", url);
			}
		}

		newChat() {
			if (this.busy) return;
			this.clearAttachment();
			this.setSession(null);
			this.showEmpty();
			this.$(".bee-sidebar").removeClass("show");
			this.$(".bee-input").focus();
		}

		openSession(name) {
			if (!this.boot) {
				this.pendingSession = name;
				return;
			}
			this.pendingSession = null;
			if (!name || this.busy) return;
			this.clearAttachment();
			this.$(".bee-sidebar").removeClass("show");
			this.$(".bee-thread").html(`<div class="bee-thinking"><span class="bee-dots"><span></span><span></span><span></span></span></div>`);
			frappe.call({
				method: "bee_ai.api.get_messages",
				args: { session: name },
				error: () => this.newChat(),
			}).then((r) => {
				const data = r.message || {};
				this.setSession(name, data.title);
				const $t = this.$(".bee-thread").empty();
				const msgs = data.messages || [];
				msgs.forEach((m, i) => {
					if (m.role === "user") this.addUser(m.content, m.file);
					else this.addBot(m, { last: i === msgs.length - 1 });
				});
				if (!msgs.length) this.showEmpty();
				this.scroll(true);
			});
		}

		rename(name) {
			if (!name) return;
			const current = (this.sessions.find((s) => s.name === name) || {}).title || "";
			frappe.prompt({ fieldname: "title", fieldtype: "Data", label: __("Chat name"), default: current, reqd: 1 }, (v) => {
				frappe.call("bee_ai.api.rename_session", { session: name, title: v.title }).then(() => {
					if (name === this.session) this.$(".bee-topbar-title").text(v.title);
					this.loadSessions();
				});
			}, __("Rename chat"));
		}

		remove(name) {
			if (!name) return;
			frappe.confirm(__("Delete this chat?"), () => {
				frappe.call("bee_ai.api.delete_session", { session: name }).then(() => {
					if (name === this.session) this.newChat();
					this.loadSessions();
				});
			});
		}

		/* rendering */

		showEmpty() {
			const name = (frappe.session.user_fullname || "").split(" ")[0];
			const hour = new Date().getHours();
			const greet = hour < 12 ? __("Good morning") : hour < 17 ? __("Good afternoon") : __("Good evening");
			const welcome = (this.boot && this.boot.welcome_message) || __("Ask about sales, purchases, stock, customers, HR and more. Answers come from your live ERPNext data.");
			const starters = this.boot && this.boot.starters && this.boot.starters.length ? this.boot.starters.map((s) => ({ title: s.title, text: s.prompt })) : STARTERS;
			this.$(".bee-thread").html(`
				<div class="bee-empty">
					<div class="bee-logo">${this.logoHtml || ico("bee")}</div>
					<h2>${esc(greet)}${name ? ", " + esc(name) : ""}</h2>
					<p>${esc(welcome)}</p>
					${this.savedChips()}
					<div class="bee-starters">${starters.map((s) => `<button class="bee-starter" data-text="${esc(s.text)}"><b>${esc(s.title)}</b><span>${esc(s.text)}</span></button>`).join("")}</div>
				</div>`);
		}

		addUser(text, file) {
			this.$(".bee-empty").remove();
			const save = this.boot && this.boot.saved_prompts ? `<button class="bee-icon-btn sm bee-save-q" title="${__("Save this question")}">${ico("star")}</button>` : "";
			const chip = file ? `<div class="bee-bubble-file">${ico("sheet")} ${esc(file)}</div>` : "";
			const $m = $(`<div class="bee-msg user">${save}<div class="bee-bubble">${chip}${esc(text)}</div></div>`);
			$m.data("text", text);
			this.$(".bee-thread").append($m);
		}

		addBot(m, { last = false, error = false, retryText = null } = {}) {
			this.$(".bee-empty").remove();
			if (last) this.$(".bee-suggestions").remove();
			const $msg = $(`<div class="bee-msg bot ${error ? "error" : ""}">
				<div class="bee-avatar">${this.logoHtml || ico("bee")}</div>
				<div class="bee-body"><div class="bee-answer">${markdown(m.content || m.answer || "")}</div></div>
			</div>`);
			$msg.data("text", m.content || m.answer || "");
			const $body = $msg.find(".bee-body");

			const displays = (m.displays || (m.display ? [m.display] : [])).filter((d) => d && (d.type === "file" || (d.rows && d.rows.length)));
			displays.forEach((d) => $body.append(d.type === "file" ? this.renderFile(d) : this.renderDisplay(d)));
			const features = (this.boot && this.boot.features) || {};
			if (!error && m.name && features.reports && displays.some((d) => d.type !== "file")) {
				$body.append(`<div class="bee-report-bar">
					<button class="bee-btn sm bee-save-report" data-msg="${esc(m.name)}">${ico("report")} ${__("Save as report")}</button>
					<button class="bee-btn sm bee-pdf" data-msg="${esc(m.name)}">${ico("download")} ${__("Download PDF")}</button></div>`);
			}
			if (m.action) $body.append(this.renderAction(m.action, m.name));
			if (m.trace && m.trace.length) {
				$body.append(`<div class="bee-trace">${m.trace.map((t) => `${t.ok ? "✓" : "✗"} ${esc(t.tool)} ${esc(JSON.stringify(t.args)).slice(0, 160)}`).join("<br>")}</div>`);
			}

			if (error) {
				if (retryText) $body.append(`<div class="bee-tools" style="opacity:1"><button class="bee-btn bee-retry" data-text="${esc(retryText)}">${__("Try again")}</button></div>`);
			} else {
				const speak = this.boot && (this.boot.voice_output || window.speechSynthesis) ? `<button class="bee-icon-btn sm bee-speak" title="${__("Read aloud")}">${ico("speaker")}</button>` : "";
				const reacts = m.name
					? `<button class="bee-icon-btn sm bee-react ${m.user_reaction === "thumbsup" ? "on" : ""}" data-r="thumbsup" data-name="${esc(m.name)}" title="${__("Good answer")}">${ico("up")}</button>
					   <button class="bee-icon-btn sm bee-react ${m.user_reaction === "thumbsdown" ? "on" : ""}" data-r="thumbsdown" data-name="${esc(m.name)}" title="${__("Bad answer")}">${ico("down")}</button>`
					: "";
				const cached = m.cached ? `<span class="bee-cached" title="${__("Same question was answered a moment ago, so no AI cost")}">${ico("bolt")} ${__("Instant")}</span>` : "";
				const offline = m.offline ? `<span class="bee-cached bee-offline" title="${__("Answered from your data without AI")}">${ico("cloudoff")} ${__("Offline answer")}</span>` : "";
				$body.append(`<div class="bee-tools"><button class="bee-icon-btn sm bee-copy" title="${__("Copy")}">${ico("copy")}</button>${speak}${reacts}${cached}${offline}</div>`);
			}
			if (last && m.suggestions && m.suggestions.length) {
				$body.append(`<div class="bee-suggestions">${m.suggestions.map((s) => `<button class="bee-chip" data-text="${esc(s)}">${esc(s)}</button>`).join("")}</div>`);
			}
			this.$(".bee-thread").append($msg);
			$msg.find(".bee-card").each((_, el) => this.initCard($(el)));
			return $msg;
		}

		renderFile(d) {
			return $(`<a class="bee-file" href="${esc(d.file_url)}" target="_blank" rel="noopener">
				<span class="bee-file-icon">${ico("file")}</span>
				<span class="bee-file-text"><b>${esc(d.title || d.file_name)}</b><small>${esc(d.file_name)}</small></span>
				<span class="bee-file-dl">${ico("download")}</span></a>`);
		}

		saveReport($btn) {
			const msg = $btn.data("msg");
			frappe.prompt(
				{ fieldname: "title", fieldtype: "Data", label: __("Report title"), reqd: 1, default: (this.$(".bee-topbar-title").text() || "").slice(0, 120) },
				(v) => {
					$btn.prop("disabled", true);
					frappe
						.call({ method: "bee_ai.reports.save_report", args: { message: msg, title: v.title }, error: () => $btn.prop("disabled", false) })
						.then((r) => {
							const res = r.message || {};
							$btn.replaceWith(`<a class="bee-btn sm" href="${esc(res.url)}" target="_blank">✓ ${__("Saved")}: ${esc(res.name)}</a>`);
						});
				},
				__("Save as report"),
				__("Save")
			);
		}

		renderDisplay(d) {
			const cols = d.columns || [];
			const rows = d.rows || [];
			const chartable = d.chart && d.chart.value_keys && d.chart.value_keys.length && rows.length >= 2 && rows.length <= 60;
			const head = cols.map((c) => `<th class="${NUMERIC.includes(c.fieldtype) ? "num" : ""}">${esc(c.label || c.key)}</th>`).join("");
			const body = rows
				.map((r) => `<tr>${cols.map((c) => `<td class="${NUMERIC.includes(c.fieldtype) ? "num" : ""}" title="${esc(r[c.key])}">${fmt(r[c.key], c)}</td>`).join("")}</tr>`)
				.join("");
			const title = d.title || (d.doctype ? __(d.doctype) : __("Result"));
			const $card = $(`<div class="bee-card">
				<div class="bee-card-head">
					<span class="bee-card-title">${esc(title)} · ${rows.length === 1 ? __("1 row") : __("{0} rows", [rows.length])}</span>
					${chartable ? `<button class="bee-tab" data-tab="chart">${__("Chart")}</button><button class="bee-tab" data-tab="table">${__("Table")}</button>` : ""}
					<button class="bee-icon-btn sm bee-csv" title="${__("Download CSV")}">${ico("download")}</button>
				</div>
				<div class="bee-table-wrap"><table class="bee-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
				${chartable ? `<div class="bee-chart" style="display:none"></div>` : ""}
			</div>`);
			$card.data("display", d);
			return $card;
		}

		initCard($card) {
			const d = $card.data("display");
			if (!d || !$card.find(".bee-chart").length) return;
			const isTrend = (d.chart.label_keys || []).some((k) => ["period", "day", "week", "year"].includes(k));
			const few = (d.rows || []).length <= 12;
			// Trends and small group comparisons read better as a chart first.
			setTimeout(() => this.switchTab($card.find(`.bee-tab[data-tab="${isTrend || few ? "chart" : "table"}"]`)), 0);
		}

		switchTab($btn) {
			const $card = $btn.closest(".bee-card");
			const tab = $btn.data("tab");
			$card.find(".bee-tab").removeClass("active");
			$btn.addClass("active");
			$card.find(".bee-table-wrap").toggle(tab === "table");
			const $chart = $card.find(".bee-chart").toggle(tab === "chart");
			if (tab === "chart" && !$card.data("chart")) {
				const d = $card.data("display");
				const labelKeys = d.chart.label_keys || [];
				const cols = d.columns || [];
				const labels = d.rows.map((r) => labelKeys.map((k) => r[k] ?? __("Not Set")).join(" · ") || "");
				// Only plot metrics on the same scale as the first one (e.g. amounts, not amounts + counts).
				const typeOf = (k) => (cols.find((c) => c.key === k) || {}).fieldtype;
				const keys = d.chart.value_keys.filter((k) => typeOf(k) === typeOf(d.chart.value_keys[0])).slice(0, 3);
				let datasets = keys.map((k) => ({
					name: (cols.find((c) => c.key === k) || {}).label || k,
					values: d.rows.map((r) => flt(r[k])),
				}));
				if (d.chart.forecast_from) {
					// Forecast: value line plus the likely range, which opens up after the last actual period.
					const v = d.chart.value_keys[0];
					// Range lines first so the main line is drawn on top of them.
					datasets = [
						{ name: __("High"), values: d.rows.map((r) => flt(r.high ?? r[v])) },
						{ name: __("Low"), values: d.rows.map((r) => flt(r.low ?? r[v])) },
						{ name: (cols.find((c) => c.key === v) || {}).label || __("Value"), values: d.rows.map((r) => flt(r[v])) },
					];
				}
				const isTrend = labelKeys.some((k) => ["period", "day", "week", "year"].includes(k));
				const palette = this.chartPalette();
				try {
					const chart = new frappe.Chart($chart[0], {
						data: { labels, datasets },
						type: isTrend ? "line" : "bar",
						height: 240,
						// No entry animation: the animated bars start at height 0 and can stay
						// invisible if the page re-renders mid-animation. Draw final shapes directly.
						animate: 0,
						colors: d.chart.forecast_from ? ["#c5ccd4", "#c5ccd4", palette[0]] : palette,
						axisOptions: { xIsSeries: isTrend ? 1 : 0, shortenYAxisNumbers: 1 },
						lineOptions: { regionFill: d.chart.forecast_from ? 0 : 1, dotSize: 4 },
						barOptions: { spaceRatio: 0.4 },
						tooltipOptions: { formatTooltipY: (v) => format_number(v, null, 2) },
					});
					$card.data("chart", chart);
					if (!isTrend && datasets.length === 1 && palette.length > 1) this.colorBars($chart[0], palette);
				} catch (e) {
					$chart.html(`<div class="text-muted small p-3">${__("Chart not available")}</div>`);
				}
			}
		}

		chartPalette() {
			// Chart colours come from their own setting, not the brand colour.
			const p = ((this.boot && this.boot.chart_palette) || []).filter((c) => /^#[0-9a-f]{6}$/i.test(c));
			return p.length ? p : ["#2490ef", "#f59e0b", "#22a06b", "#8e5cf6", "#e5484d", "#12a5a5", "#e5578f", "#6b7a8f"];
		}

		colorBars(el, palette) {
			// Frappe Charts colours by series; with one series give each bar its own colour.
			// The chart redraws its SVG on resize, so recolour whenever that happens.
			const paint = () =>
				el.querySelectorAll(".dataset-units rect.bar").forEach((r, i) => {
					r.style.fill = palette[i % palette.length];
				});
			paint();
			new MutationObserver(paint).observe(el, { childList: true, subtree: true });
		}

		exportCsv($card) {
			const d = $card.data("display");
			if (!d) return;
			const cols = d.columns || [];
			const q = (v) => {
				const s = v === null || v === undefined ? "" : String(v);
				return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
			};
			const csv = [cols.map((c) => q(c.label || c.key)).join(","), ...d.rows.map((r) => cols.map((c) => q(r[c.key])).join(","))].join("\n");
			const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8;" });
			const a = document.createElement("a");
			a.href = URL.createObjectURL(blob);
			a.download = `${frappe.scrub(d.title || d.doctype || "bee-ai")}-${frappe.datetime.now_date()}.csv`;
			a.click();
			setTimeout(() => URL.revokeObjectURL(a.href), 1000);
		}

		renderAction(action, msgName) {
			const rows = Object.entries(action.values || {})
				.map(([k, v]) => `<dt>${esc(frappe.unscrub(k))}</dt><dd>${inline(esc(typeof v === "object" ? JSON.stringify(v) : v))}</dd>`)
				.join("");
			let footer = `<div class="bee-action-buttons">
				<button class="bee-btn primary bee-confirm" data-id="${esc(action.id)}" data-msg="${esc(msgName || "")}">${__("Confirm")}</button>
				<button class="bee-btn bee-cancel" data-id="${esc(action.id)}" data-msg="${esc(msgName || "")}">${__("Cancel")}</button></div>`;
			if (action.state === "done" && action.result) {
				footer = this.actionDone(action.result);
			} else if (action.state === "failed" && action.result) {
				footer = this.actionFailed(action.result) + footer.replace(__("Confirm"), __("Try again"));
			} else if (action.state === "cancelled") {
				footer = `<div class="text-muted">${__("Cancelled")}</div>`;
			}
			return $(`<div class="bee-action"><div class="bee-action-title">${esc(action.label)}</div><dl>${rows}</dl>${footer}</div>`);
		}

		actionDone(res) {
			const link = res.url ? ` <a href="${esc(res.url)}" target="_blank">${esc(res.name || __("Open"))}</a>` : "";
			return `<div class="bee-action-done">✓ ${esc(res.message || __("Done"))}${link}</div>${this.actionFailedRows(res)}`;
		}

		// Rows of an import that did not go in, each with ERPNext's own message.
		actionFailedRows(res) {
			const rows = res.failed || [];
			if (!rows.length) return "";
			return `<ul class="bee-action-errors">${rows.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`;
		}

		actionFailed(res) {
			const link = res.url ? ` <a href="${esc(res.url)}" target="_blank">${esc(res.name || __("Open"))}</a>` : "";
			const error = res.error ? `<div><b>${__("ERPNext says")}:</b> ${esc(res.error)}</div>` : "";
			const reason = res.reason ? `<div><b>${__("Reason")}:</b> ${esc(res.reason)}</div>` : "";
			return `<div class="bee-action-failed"><div>✗ ${esc(res.message || __("Not done."))}${link}</div>${error}${reason}${this.actionFailedRows(res)}</div>`;
		}

		confirmAction($btn, ok) {
			const id = $btn.data("id");
			const msg = $btn.data("msg") || null;
			const $box = $btn.closest(".bee-action");
			$box.find("button").prop("disabled", true);
			frappe
				.call({ method: ok ? "bee_ai.api.confirm_action" : "bee_ai.api.cancel_action", args: { action_id: id, message: msg }, error: () => $box.find("button").prop("disabled", false) })
				.then((r) => {
					if (!ok) {
						$box.find(".bee-action-buttons").replaceWith(`<div class="text-muted">${__("Cancelled")}</div>`);
						return;
					}
					const res = r.message || {};
					$box.find(".bee-action-failed").remove();
					if (res.ok === 0) {
						// Nothing was saved: show ERPNext's message and the reason, and let the user try again.
						$box.find(".bee-action-buttons").before(this.actionFailed(res));
						$box.find("button").prop("disabled", false);
						$box.find(".bee-confirm").text(__("Try again"));
						frappe.show_alert({ message: res.message || __("Not done."), indicator: "red" });
						this.scroll();
						return;
					}
					$box.find(".bee-action-buttons").replaceWith(this.actionDone(res));
					frappe.show_alert({ message: res.message || __("Done"), indicator: res.partial ? "orange" : "green" });
				});
		}

		react($btn) {
			const name = $btn.data("name");
			const r = $btn.hasClass("on") ? null : $btn.data("r");
			const send = (note) =>
				frappe.call("bee_ai.api.set_reaction", { message: name, reaction: r, note: note || null }).then(() => {
					$btn.closest(".bee-tools").find(".bee-react").removeClass("on");
					if (r) $btn.addClass("on");
					if (r === "thumbsdown") frappe.show_alert({ message: __("Thanks. Your admin will review this answer."), indicator: "blue" });
				});
			if (r === "thumbsdown" && this.boot && this.boot.ask_feedback) {
				const d = new frappe.ui.Dialog({
					title: __("What was wrong?"),
					fields: [{ fieldname: "note", fieldtype: "Small Text", label: __("Optional, e.g. 'Total should include draft invoices'") }],
					primary_action_label: __("Send"),
					primary_action: (v) => {
						d.hide();
						send(v.note);
					},
					secondary_action_label: __("Skip"),
					secondary_action: () => {
						d.hide();
						send(null);
					},
				});
				d.show();
				return;
			}
			send(null);
		}

		scroll(instant) {
			const el = this.$(".bee-scroll")[0];
			if (!el) return;
			if (instant) el.style.scrollBehavior = "auto";
			el.scrollTop = el.scrollHeight;
			if (instant) setTimeout(() => (el.style.scrollBehavior = ""), 50);
		}

		/* sending */

		submit() {
			const $input = this.$(".bee-input");
			const text = ($input.val() || "").trim();
			if (!text || this.busy) return;
			$input.val("").trigger("input");
			this.ask(text);
		}

		ask(text) {
			if (!text || this.busy || !this.boot || !this.boot.allowed) return;
			if (this.attachment && this.attachment.uploading) return frappe.show_alert({ message: __("Please wait, the file is still being read."), indicator: "orange" });
			const fromVoice = this.voiceQuestion;
			this.voiceQuestion = false;
			this.busy = true;
			this.$(".bee-send").prop("disabled", true);
			this.$(".bee-suggestions").remove();
			const attached = this.attachment && this.attachment.file ? this.attachment : null;
			this.addUser(text, attached && attached.file_name);
			const $thinking = $(`<div class="bee-msg bot"><div class="bee-avatar">${ico("bee")}</div><div class="bee-thinking"><span class="bee-dots"><span></span><span></span><span></span></span><span class="bee-thinking-text">${__("Thinking…")}</span></div></div>`);
			this.$(".bee-thread").append($thinking);
			this.$pending = $thinking;
			this.scroll();

			frappe
				.call({
					method: "bee_ai.api.send_message",
					args: { message: text, session: this.session, file: attached ? attached.file : null },
					error: () => {
						$thinking.remove();
						this.addBot({ content: __("Something went wrong. Please try again.") }, { error: true, retryText: text });
						this.done();
					},
				})
				.then((r) => {
					$thinking.remove();
					const res = r.message || {};
					const isNew = !this.session && res.session;
					if (res.session) this.setSession(res.session, res.session_title || this.$(".bee-topbar-title").text());
					if (res.error) {
						this.addBot({ content: res.error }, { error: true, retryText: text });
					} else {
						this.addBot({ name: res.message, cached: res.cached, offline: res.offline, content: res.answer, displays: res.displays, action: res.action, suggestions: res.suggestions, trace: res.trace }, { last: true });
						if (fromVoice && this.boot.voice_output) this.speak(res.answer);
					}
					if (res.remaining_today !== undefined) this.updateQuota(res.remaining_today);
					if (isNew) this.loadSessions();
					this.done();
				});
		}

		/* files */

		upload(file) {
			if (!this.boot || !this.boot.uploads || this.busy) return;
			const ext = (file.name.split(".").pop() || "").toLowerCase();
			if (!["xlsx", "xls", "csv", "pdf", "txt"].includes(ext)) {
				return frappe.show_alert({ message: __("Please attach an Excel, CSV, PDF or text file."), indicator: "orange" });
			}
			const limit = this.boot.max_upload_mb || 5;
			if (file.size > limit * 1024 * 1024) {
				return frappe.show_alert({ message: __("This file is larger than {0} MB.", [limit]), indicator: "orange" });
			}
			this.attachment = { uploading: true, file_name: file.name };
			this.renderAttachment();
			const form = new FormData();
			form.append("file", file, file.name);
			fetch("/api/method/bee_ai.api.upload_file", {
				method: "POST",
				body: form,
				headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token || "" },
			})
				.then(async (r) => {
					const j = await r.json().catch(() => ({}));
					if (!r.ok || !j.message) {
						let msg = __("Could not read this file.");
						try {
							msg = JSON.parse(JSON.parse(j._server_messages)[0]).message || msg;
						} catch (e) {
							/* keep the generic message */
						}
						throw new Error(msg);
					}
					this.attachment = j.message;
					this.renderAttachment();
					this.$(".bee-input").focus();
				})
				.catch((e) => {
					this.clearAttachment();
					frappe.show_alert({ message: e.message || __("Upload failed."), indicator: "red" });
				});
		}

		renderAttachment() {
			const a = this.attachment;
			const $a = this.$(".bee-attachment");
			if (!a) {
				$a.addClass("hidden").empty();
				this.$(".bee-input").attr("placeholder", __("Ask anything about your business…"));
				return;
			}
			const meta = a.uploading
				? __("Reading…")
				: a.kind === "table"
				? __("{0} rows · {1} columns", [a.rows, (a.columns || []).length])
				: a.pages
				? __("{0} pages", [a.pages])
				: __("Text");
			$a.removeClass("hidden").html(`<div class="bee-file-chip ${a.uploading ? "loading" : ""}">
				<span class="bee-file-ico">${ico("sheet")}</span>
				<span class="bee-file-text"><b>${esc(a.file_name)}</b><small>${esc(meta)}</small></span>
				<button class="bee-icon-btn sm bee-attachment-remove" title="${__("Remove file")}">${ico("close")}</button>
			</div>`);
			this.$(".bee-input").attr("placeholder", a.kind === "table" ? __("Ask about this sheet, e.g. total by customer, or import it…") : __("Ask about this file…"));
		}

		clearAttachment() {
			this.attachment = null;
			this.renderAttachment();
		}

		showPartial(text) {
			const $p = this.$pending;
			if (!text) {
				$p.find(".bee-stream").remove();
				$p.find(".bee-thinking").show();
				return;
			}
			$p.find(".bee-thinking").hide();
			let $s = $p.find(".bee-stream");
			if (!$s.length) $s = $(`<div class="bee-body bee-stream"><div class="bee-answer"></div></div>`).appendTo($p);
			const $a = $s.find(".bee-answer").html(markdown(text));
			const $last = $a.find("p, li, td, h1, h2, h3, h4").last();
			($last.length ? $last : $a).append(`<span class="bee-caret"></span>`);
			const $t = this.$(".bee-thread");
			// Follow the text only if the user has not scrolled up to read something.
			if ($t[0].scrollHeight - $t.scrollTop() - $t.innerHeight() < 160) this.scroll();
		}

		done() {
			this.busy = false;
			this.$pending = null;
			this.$(".bee-send").prop("disabled", !this.$(".bee-input").val().trim());
			this.scroll();
			if (window.innerWidth > 700) this.$(".bee-input").focus();
		}

		/* voice */

		toggleMic() {
			const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
			if (!SR) return frappe.msgprint(__("Voice input needs Google Chrome or Microsoft Edge."));
			if (this.recognition) {
				this.recognition.stop();
				return;
			}
			const rec = new SR();
			rec.lang = this.voiceLang();
			rec.interimResults = true;
			rec.continuous = false;
			const $input = this.$(".bee-input");
			const base = $input.val() ? $input.val() + " " : "";
			let finalText = "";
			rec.onresult = (e) => {
				let interim = "";
				for (let i = e.resultIndex; i < e.results.length; i++) {
					if (e.results[i].isFinal) finalText += e.results[i][0].transcript;
					else interim += e.results[i][0].transcript;
				}
				$input.val(base + finalText + interim).trigger("input");
			};
			rec.onend = () => {
				this.recognition = null;
				this.$(".bee-mic").removeClass("listening");
				if (finalText.trim()) {
					this.voiceQuestion = true;
					this.submit();
				}
			};
			rec.onerror = (e) => {
				if (e.error === "not-allowed") frappe.msgprint(__("Please allow microphone access in your browser."));
			};
			this.recognition = rec;
			this.$(".bee-mic").addClass("listening");
			rec.start();
		}

		voiceLang() {
			const def = (this.boot && this.boot.voice_language) || (frappe.boot.bee_ai && frappe.boot.bee_ai.voice_language) || "en-IN";
			if (!this.boot || !this.boot.voice_switch) return def;
			try {
				return localStorage.getItem("bee_ai_voice_lang") || def;
			} catch (e) {
				return def;
			}
		}

		setVoiceLang(lang) {
			try {
				localStorage.setItem("bee_ai_voice_lang", lang);
			} catch (e) {
				/* private window: keep it for this page only */
			}
			this.boot.voice_language = lang;
			const hi = lang === "hi-IN";
			this.$(".bee-lang")
				.removeClass("hidden")
				.toggleClass("hi", hi)
				.text(hi ? "हिं" : "EN")
				.attr("title", hi ? __("Speaking Hindi. Click for English.") : __("Speaking English. Click for Hindi."));
			this.$(".bee-input").attr("lang", hi ? "hi" : "en");
		}

		speechLang(text) {
			// Hindi script is read in a Hindi voice whatever the setting; otherwise use the chosen language.
			return /[\u0900-\u097F]/.test(text) ? "hi-IN" : this.voiceLang();
		}

		speak(text, $btn) {
			text = (text || "")
				.replace(/```[\s\S]*?```/g, " ")
				.replace(/^\s*\|.*\|\s*$/gm, " ")
				.replace(/[*`#|_>]/g, "")
				.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
				.slice(0, 3000);
			if (!text) return;
			if (this.audio) {
				this.audio.pause();
				this.audio = null;
			}
			if (window.speechSynthesis && window.speechSynthesis.speaking) {
				window.speechSynthesis.cancel();
				if ($btn) return;
			}
			const browserSpeak = () => {
				if (!window.speechSynthesis) return;
				const lang = this.speechLang(text);
				const voices = window.speechSynthesis.getVoices() || [];
				const base = lang.split("-")[0];
				const voice = voices.find((v) => v.lang === lang) || voices.find((v) => (v.lang || "").replace("_", "-").startsWith(base + "-"));
				// Chrome stops reading long text after about 15 seconds, so read it sentence by sentence.
				const parts = text.match(/[^.!?।\n]+[.!?।]*\s*/g) || [text];
				let chunk = "";
				const chunks = [];
				parts.forEach((part) => {
					if ((chunk + part).length > 220 && chunk) {
						chunks.push(chunk);
						chunk = "";
					}
					chunk += part;
				});
				if (chunk.trim()) chunks.push(chunk);
				chunks.forEach((c) => {
					const u = new SpeechSynthesisUtterance(c.trim());
					u.lang = lang;
					if (voice) u.voice = voice;
					window.speechSynthesis.speak(u);
				});
			};
			if (!this.boot.voice_output) return browserSpeak();
			frappe.call({ method: "bee_ai.tts_api.synthesize", args: { text } }).then((r) => {
				const res = r.message || {};
				if (res.audio) {
					this.audio = new Audio(res.audio);
					this.audio.play();
				} else browserSpeak();
			});
		}
	};

	/* ── Floating launcher ─────────────────────────────────────────────── */

	bee_ai.Launcher = class Launcher {
		constructor() {
			const logo = (frappe.boot.bee_ai || {}).logo;
			this.$btn = $(`<button class="bee-launcher bee-root" title="${esc((frappe.boot.bee_ai || {}).assistant_name || "Bee AI")}">${logo ? `<img src="${esc(logo)}" alt="">` : ico("bee")}</button>`).appendTo("body");
			this.$panel = $(`<div class="bee-panel bee-root"></div>`).appendTo("body");
			this.chat = null;
			this.$btn.on("click", () => this.toggle());
		}

		toggle(force) {
			const open = force !== undefined ? force : !this.$panel.hasClass("open");
			if (open && !this.chat) this.chat = new bee_ai.Chat({ wrapper: this.$panel, mode: "panel", on_close: () => this.toggle(false) });
			this.$panel.toggleClass("open", open);
			if (open) setTimeout(() => this.$panel.find(".bee-input").focus(), 50);
		}

		ask(text) {
			this.toggle(true);
			const wait = () => (this.chat.boot ? this.chat.ask(text) : setTimeout(wait, 150));
			wait();
		}
	};

	bee_ai.markdown = markdown;

	$(document).on("app_ready", () => {
		const b = frappe.boot.bee_ai;
		if (b) setLogoBackground(b.brand_color);
		if (!b || !b.allowed || !b.show_floating_button || bee_ai.launcher) return;
		bee_ai.launcher = new bee_ai.Launcher();
	});
})();
