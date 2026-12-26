// Copyright (c) 2026, Bee AI and contributors
// For license information, please see license.txt

frappe.ui.form.on("Bee AI Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Test Connection"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Please save the settings first."));
				return;
			}
			frappe.call({
				method: "bee_ai.api.test_connection",
				freeze: true,
				freeze_message: __("Contacting the AI service…"),
				callback: (r) => {
					const res = r.message || {};
					frappe.msgprint({
						title: res.ok ? __("Connected") : __("Connection failed"),
						indicator: res.ok ? "green" : "red",
						message: frappe.utils.escape_html(res.message || "").replace(/\n/g, "<br>"),
					});
				},
			});
		});
		frm.add_custom_button(__("Offline Questions"), () => frappe.set_route("List", "Bee AI Intent"));
		frm.add_custom_button(__("Usage Log"), () => frappe.set_route("List", "Bee AI Usage Log"));
		frm.add_custom_button(__("Dashboard"), () => frappe.set_route("bee-ai-dashboard"));
		if (frm.doc.enable_telegram) {
			frm.add_custom_button(
				frm.doc.telegram_bot_username ? __("Reconnect Telegram") : __("Connect Telegram"),
				() => {
					if (frm.is_dirty()) return frappe.msgprint(__("Please save the settings first."));
					frappe.call({ method: "bee_ai.bots.connect_telegram", freeze: true, freeze_message: __("Connecting to Telegram…") }).then((r) => {
						const res = r.message || {};
						frappe.msgprint({
							title: __("Telegram connected"),
							indicator: "green",
							message: __("Bot @{0} is ready. Users can now click Telegram at the bottom of the Bee AI chat sidebar.", [frappe.utils.escape_html(res.bot || "")]),
						});
						frm.reload_doc();
					});
				},
				__("Bots")
			);
		}
		if (frm.doc.enable_telegram || frm.doc.enable_whatsapp_bot) {
			frm.add_custom_button(__("Linked Users"), () => frappe.set_route("List", "Bee AI Bot Link"), __("Bots"));
		}
		if (frm.doc.enable_whatsapp_bot && !frm.doc.whatsapp_webhook_url) {
			frappe.call("bee_ai.bots.whatsapp_webhook_url").then((r) => frm.set_value("whatsapp_webhook_url", r.message));
		}
		bee_ai_zoho_buttons(frm);
	},
	enable_whatsapp_bot(frm) {
		frm.trigger("refresh");
	},
	enable_zoho(frm) {
		frm.trigger("refresh");
	},
});

const ZOHO = "bee_ai.connectors.zoho.auth.";

function bee_ai_zoho_buttons(frm) {
	// Coming back from the Zoho sign-in page.
	const params = new URLSearchParams(window.location.search);
	if (params.get("zoho")) {
		const ok = params.get("zoho") === "connected";
		frappe.msgprint({
			title: ok ? __("Zoho connected") : __("Zoho not connected"),
			indicator: ok ? "green" : "red",
			message: frappe.utils.escape_html(params.get("zoho_message") || ""),
		});
		window.history.replaceState(null, "", window.location.pathname);
	}
	if (!frm.doc.enable_zoho) return;
	if (!frm.doc.zoho_redirect_url) {
		frappe.call(ZOHO + "get_redirect_url").then((r) => {
			// Shown only; not a change the admin has to save.
			frm.doc.zoho_redirect_url = r.message;
			frm.refresh_field("zoho_redirect_url");
		});
	}
	const saved = () => {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Please save the settings first."));
			return false;
		}
		return true;
	};
	const group = __("Zoho");
	frm.add_custom_button(
		frm.doc.zoho_connected_as ? __("Reconnect Zoho") : __("Connect Zoho"),
		() => {
			if (!saved()) return;
			frappe.call(ZOHO + "get_authorize_url").then((r) => {
				if (r.message) window.location.href = r.message;
			});
		},
		group
	);
	if (!frm.doc.zoho_connected_as) return;
	const choose = (product, label) =>
		frm.add_custom_button(
			label,
			() => {
				if (!saved()) return;
				frappe.call({ method: ZOHO + "list_organizations", args: { product }, freeze: true }).then((r) => {
					const orgs = r.message || [];
					if (!orgs.length) return frappe.msgprint(__("No organization found in this Zoho account."));
					const d = new frappe.ui.Dialog({
						title: label,
						fields: [{ fieldname: "org", fieldtype: "Select", label: __("Organization"), reqd: 1, options: orgs.map((o) => ({ value: o.id, label: `${o.name} (${o.id})` })) }],
						primary_action_label: __("Use this"),
						primary_action(v) {
							const org = orgs.find((o) => o.id === v.org);
							frappe.call({ method: ZOHO + "set_organization", args: { product, organization_id: org.id, organization_name: org.name } }).then(() => {
								d.hide();
								frm.reload_doc();
							});
						},
					});
					d.show();
				});
			},
			group
		);
	if (frm.doc.enable_zoho_books) choose("books", __("Choose Books Organization"));
	if (frm.doc.enable_zoho_inventory) choose("inventory", __("Choose Inventory Organization"));
	frm.add_custom_button(
		__("Test Zoho"),
		() => {
			if (!saved()) return;
			frappe.call({ method: ZOHO + "test_connection", freeze: true, freeze_message: __("Contacting Zoho…") }).then((r) => {
				const res = r.message || {};
				frappe.msgprint({
					title: res.ok ? __("Zoho is working") : __("Zoho problem"),
					indicator: res.ok ? "green" : "red",
					message: frappe.utils.escape_html(res.message || "").replace(/\n/g, "<br>"),
				});
			});
		},
		group
	);
	frm.add_custom_button(
		__("Disconnect Zoho"),
		() =>
			frappe.confirm(__("Disconnect Zoho? Bee AI will stop reading Zoho data until you connect again."), () =>
				frappe.call({ method: ZOHO + "disconnect" }).then(() => frm.reload_doc())
			),
		group
	);
}
