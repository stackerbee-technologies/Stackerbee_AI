app_name = "bee_ai"
app_title = "Bee AI"
app_publisher = "Bee AI"
app_description = "AI assistant for ERPNext: answers questions from live ERP data with each user's own permissions"
app_email = "anilkmt007@gmail.com"
app_license = "mit"
required_apps = ["frappe/erpnext"]

# Desk assets (plain files, no build step needed)
app_include_js = [
	"/assets/bee_ai/js/bee_ai_chat.js",
	"/assets/bee_ai/js/voice_control.js",
]
app_include_css = ["/assets/bee_ai/css/bee_ai.css"]

boot_session = "bee_ai.boot.boot_session"

after_install = "bee_ai.install.after_install"
after_migrate = "bee_ai.install.after_migrate"

scheduler_events = {
	"hourly": ["bee_ai.alerts.run_due_alerts"],
	"daily": ["bee_ai.audit.delete_old_entries"],
}
