// Copyright (c) 2026, Bee AI and contributors
// For license information, please see license.txt

frappe.ui.form.on("Bee AI Alert", {
	refresh(frm) {
		frm.toggle_display("weekday", frm.doc.frequency === "Weekly");
		frm.toggle_display("day_of_month", frm.doc.frequency === "Monthly");
		if (!frm.is_new()) {
			frm.add_custom_button(__("Send Now"), () =>
				frm.call({ doc: frm.doc, method: "run_now", freeze: true, freeze_message: __("Asking…") }).then((r) => {
					frappe.show_alert({ message: r.message || __("Sent"), indicator: "green" });
					frm.reload_doc();
				})
			);
		}
	},
	frequency(frm) {
		frm.trigger("refresh");
	},
});
