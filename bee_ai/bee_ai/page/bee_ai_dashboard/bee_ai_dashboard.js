// Bee AI Dashboard: usage, cost, failures and feedback for administrators.
frappe.pages["bee-ai-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Bee AI Dashboard"), single_column: true });
	wrapper.dash = new BeeAIDashboard(page);
};

frappe.pages["bee-ai-dashboard"].on_page_show = function (wrapper) {
	wrapper.dash && wrapper.dash.refresh();
};

class BeeAIDashboard {
	constructor(page) {
		this.page = page;
		this.days = 30;
		this.$body = $(`<div class="bee-dash"></div>`).appendTo(page.main);
		this.range = page.add_select(__("Period"), [
			{ value: 7, label: __("Last 7 days") },
			{ value: 30, label: __("Last 30 days") },
			{ value: 90, label: __("Last 90 days") },
		]);
		$(this.range).val(30).on("change", () => {
			this.days = cint($(this.range).val());
			this.refresh();
		});
		page.set_secondary_action(__("Settings"), () => frappe.set_route("Form", "Bee AI Settings"));
		page.add_inner_button(__("Audit Log"), () => frappe.set_route("List", "Bee AI Audit Log"));
		page.add_inner_button(__("Open Chat"), () => frappe.set_route("bee-ai"));
		this.$body.on("click", ".bee-fb-rule", (e) => this.addRule($(e.currentTarget).closest(".bee-fb")));
		this.$body.on("click", ".bee-fb-ignore", (e) => this.setStatus($(e.currentTarget).closest(".bee-fb"), "Ignored"));
		this.$body.on("click", ".bee-fb-fixed", (e) => this.setStatus($(e.currentTarget).closest(".bee-fb"), "Fixed"));
	}

	refresh() {
		frappe.call("bee_ai.dashboard.get_data", { days: this.days }).then((r) => this.render(r.message || {}));
	}

	render(d) {
		const k = d.kpis || {};
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const num = (v) => format_number(v || 0, null, 0);
		const tile = (label, value, sub) =>
			`<div class="bee-kpi"><div class="bee-kpi-label">${label}</div><div class="bee-kpi-value">${value}</div>${sub ? `<div class="bee-kpi-sub">${sub}</div>` : ""}</div>`;
		const satisfaction = k.thumbs_up + k.thumbs_down ? Math.round((100 * k.thumbs_up) / (k.thumbs_up + k.thumbs_down)) + "%" : "–";
		const cost = k.has_price
			? format_currency(k.cost, k.currency)
			: `<a href="/app/bee-ai-settings" class="bee-kpi-link">${__("Set prices")}</a>`;

		this.$body.html(`
			<div class="bee-kpis">
				${tile(__("Questions"), num(k.questions), __("{0} users", [num(k.users)]))}
				${tile(__("Tokens"), num(k.prompt_tokens + k.completion_tokens), __("{0} prompt · {1} answer", [num(k.prompt_tokens), num(k.completion_tokens)]))}
				${tile(__("Estimated Cost"), cost, k.questions ? __("{0} per question", [k.has_price ? format_currency(k.cost / k.questions, k.currency) : "–"]) : "")}
				${tile(__("Answered from Cache"), k.cache_rate + "%", __("{0} questions, no AI cost", [num(k.cache_hits)]))}
				${tile(__("Avg. Answer Time"), k.avg_seconds ? k.avg_seconds + "s" : "–", "")}
				${tile(__("Failed"), num(k.errors), "")}
				${tile(__("Helpful"), satisfaction, `👍 ${num(k.thumbs_up)} · 👎 ${num(k.thumbs_down)}`)}
			</div>
			${k.audit_on ? "" : `<div class="bee-dash-note">${__("Turn on Audit Log in Bee AI Settings > Features to see top questions, failures and answer times.")}</div>`}
			<div class="bee-dash-grid">
				<div class="bee-dash-card"><h5>${__("Questions per day")}</h5><div class="bee-dash-chart" data-key="questions"></div></div>
				<div class="bee-dash-card"><h5>${__("Tokens per day")}</h5><div class="bee-dash-chart" data-key="tokens"></div></div>
			</div>
			<div class="bee-dash-grid">
				<div class="bee-dash-card"><h5>${__("Top users")}</h5>
					${this.table([__("User"), __("Questions"), __("Tokens")], (d.top_users || []).map((r) => [esc(r.full_name || r.user), num(r.questions), num(r.tokens)]))}
				</div>
				<div class="bee-dash-card"><h5>${__("Most asked questions")}</h5>
					${this.table([__("Question"), __("Times"), __("Users")], (d.top_questions || []).map((r) => [esc(r.question), num(r.times), num(r.users)]))}
				</div>
			</div>
			<div class="bee-dash-card"><h5>${__("Feedback to review")} <span class="text-muted small">(${__("answers marked 👎")})</span></h5>
				<div class="bee-fbs">${(d.feedback || []).map((f) => this.feedbackCard(f, esc)).join("") || `<div class="text-muted small">${__("Nothing to review.")}</div>`}</div>
				<div class="bee-dash-rules"><b>${__("Answer Rules in use")}</b> <a href="/app/bee-ai-settings">${__("Edit")}</a>
					<pre>${esc(d.rules) || __("None yet. Rules you add from feedback appear here and are sent with every question.")}</pre></div>
			</div>
			<div class="bee-dash-card"><h5>${__("Failed questions")}</h5>
				${this.table([__("When"), __("User"), __("Question"), __("Error")], (d.failed || []).map((r) => [frappe.datetime.comment_when(r.creation), esc(r.user), esc(r.question), `<span class="text-danger">${esc(r.error)}</span>`]))}
			</div>`);

		const labels = (d.series || []).map((r) => frappe.datetime.str_to_user(r.date).slice(0, 5));
		this.$body.find(".bee-dash-chart").each((_, el) => {
			const key = $(el).data("key");
			new frappe.Chart(el, {
				data: { labels, datasets: [{ name: key === "tokens" ? __("Tokens") : __("Questions"), values: (d.series || []).map((r) => r[key]) }] },
				type: d.days > 31 ? "line" : "bar",
				height: 220,
				animate: 0,
				colors: [key === "tokens" ? "#8e5cf6" : "#2490ef"],
				axisOptions: { xIsSeries: 1, shortenYAxisNumbers: 1 },
				barOptions: { spaceRatio: 0.3 },
			});
		});
	}

	table(head, rows) {
		if (!rows.length) return `<div class="text-muted small">${__("No data yet.")}</div>`;
		return `<table class="bee-dash-table"><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
			<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
	}

	feedbackCard(f, esc) {
		return `<div class="bee-fb" data-name="${esc(f.name)}">
			<div class="bee-fb-meta">${esc(f.full_name)} · ${frappe.datetime.comment_when(f.creation)} · <a href="/app/bee-ai/${encodeURIComponent(f.session)}" target="_blank">${__("open chat")}</a></div>
			<div><b>${__("Asked")}:</b> ${esc(f.question)}</div>
			<div class="bee-fb-answer"><b>${__("Answer")}:</b> ${esc(f.answer)}</div>
			${f.feedback_note ? `<div class="bee-fb-note">“${esc(f.feedback_note)}”</div>` : ""}
			<div class="bee-fb-actions">
				<button class="btn btn-xs btn-primary bee-fb-rule">${__("Add a rule")}</button>
				<button class="btn btn-xs btn-default bee-fb-fixed">${__("Mark fixed")}</button>
				<button class="btn btn-xs btn-default bee-fb-ignore">${__("Ignore")}</button>
			</div></div>`;
	}

	addRule($card) {
		const message = $card.data("name");
		frappe.prompt(
			{
				fieldname: "rule",
				fieldtype: "Small Text",
				label: __("Rule"),
				reqd: 1,
				description: __("One short instruction the assistant must always follow, e.g. 'Sales means Sales Invoice, not Sales Order.'"),
			},
			(v) =>
				frappe.call({ method: "bee_ai.dashboard.add_rule", args: { rule: v.rule, message } }).then(() => {
					frappe.show_alert({ message: __("Rule added"), indicator: "green" });
					this.refresh();
				}),
			__("Add a rule from this feedback"),
			__("Add")
		);
	}

	setStatus($card, status) {
		frappe.call({ method: "bee_ai.dashboard.set_feedback_status", args: { message: $card.data("name"), status } }).then(() => $card.slideUp(150));
	}
}
