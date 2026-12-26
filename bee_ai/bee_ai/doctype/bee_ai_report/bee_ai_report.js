// Copyright (c) 2026, Bee AI and contributors
// For license information, please see license.txt

frappe.ui.form.on("Bee AI Report", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Download PDF"), () => {
			window.open(`/api/method/bee_ai.reports.download?name=${encodeURIComponent(frm.doc.name)}`);
		});
		frappe.call("bee_ai.reports.preview", { name: frm.doc.name }).then((r) => {
			const wrapper = frm.get_field("report_html").$wrapper;
			wrapper.empty();
			const iframe = $('<iframe style="width:100%;height:900px;border:1px solid var(--border-color);border-radius:8px;background:#fff"></iframe>');
			wrapper.append(iframe);
			iframe[0].srcdoc = r.message || "";
		});
	},
});
