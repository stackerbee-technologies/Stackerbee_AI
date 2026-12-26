import frappe


def after_install():
	_set_defaults()
	sync_offline_intents()


def after_migrate():
	frappe.cache().delete_value("bee_ai:doctype_index")
	sync_offline_intents()


def sync_offline_intents():
	"""Add the ready offline questions that are missing. Ones an administrator changed or deleted are left alone."""
	import json

	from bee_ai.engine.offline import clear_cache
	from bee_ai.engine.offline_intents import INTENTS

	if not frappe.db.table_exists("Bee AI Intent"):
		return
	known = set(frappe.get_all("Bee AI Intent", pluck="intent_key", filters={"intent_key": ["is", "set"]}))
	deleted = set(json.loads(frappe.db.get_default("bee_ai_deleted_intents") or "[]"))
	for spec in INTENTS:
		if spec["key"] in known or spec["key"] in deleted or not frappe.db.exists("DocType", spec["doctype"]):
			continue
		if frappe.db.exists("Bee AI Intent", spec["title"]):
			continue
		frappe.get_doc(
			{
				"doctype": "Bee AI Intent",
				"title": spec["title"],
				"intent_key": spec["key"],
				"is_standard": 1,
				"enabled": 1,
				"priority": spec.get("priority", 0),
				"example_question": spec.get("example"),
				"keywords": "\n".join(spec["keywords"]),
				"optional_words": spec.get("optional"),
				"exclude_words": spec.get("exclude"),
				"name_fields": spec.get("name_fields"),
				"requires_name": spec.get("requires_name", 0),
				"document_type": spec["doctype"],
				"result_type": spec["result_type"],
				"value_field": spec.get("value_field"),
				"group_by": spec.get("group_by"),
				"trend_unit": spec.get("trend_unit") or "month",
				"list_fields": spec.get("list_fields"),
				"order_by": spec.get("order_by"),
				"row_limit": spec.get("limit", 10),
				"date_field": spec.get("date_field"),
				"default_period": spec.get("default_period") or "All Time",
				"filters": json.dumps(spec["filters"]) if spec.get("filters") else None,
				"answer_template": spec["template_en"],
				"answer_template_hinglish": spec.get("template_hi"),
				"suggestions": spec.get("suggestions"),
			}
		).insert(ignore_permissions=True)
	clear_cache()


def _set_defaults():
	settings = frappe.get_single("Bee AI Settings")
	defaults = {
		"enabled": 1,
		"assistant_name": "Bee AI",
		"chatbot_endpoint": "https://openrouter.ai/api/v1/chat/completions",
		"chatbot_model": "openai/gpt-4o-mini",
		"max_tokens": 700,
		"temperature": 0.1,
		"request_timeout": 60,
		"default_daily_limit": 50,
		"data_access_mode": "All DocTypes the user can read",
		"enable_report_tool": 1,
		"history_turns": 3,
		"max_rows_to_ai": 25,
		"max_rows_display": 200,
		"max_tool_rounds": 6,
		"cache_minutes": 10,
		"show_suggestions": 1,
		"enable_voice_input": 1,
		"voice_language": "en-IN",
		"voice_language_switch": 1,
		"enable_streaming": 1,
		"enable_file_upload": 1,
		"max_upload_mb": 5,
		"max_import_rows": 500,
		"whatsapp_default_country_code": "91",
		"whatsapp_template_language": "en",
		"show_floating_button": 1,
		"enable_reports": 1,
		"enable_predictions": 1,
		"enable_document_generation": 1,
		"notification_channel": "System Notification",
		"enable_audit_log": 1,
		"audit_log_days": 180,
		"enable_feedback": 1,
		"enable_saved_prompts": 1,
		"price_currency": "USD",
		"zoho_data_center": "India (zoho.in)",
		"zoho_usage": "AI decides",
		"zoho_module_mode": "All modules of the ticked products",
		"zoho_max_records": 2000,
		"enable_provider_failover": 1,
		"provider_cooldown_minutes": 30,
		"offline_mode": "When AI is unavailable",
		"offline_strictness": "Normal",
		"show_offline_badge": 1,
		"write_access_mode": "Only DocTypes listed below",
		"chat_background": 1,
		"chat_background_opacity": 100,
	}
	# Fields added in an upgrade have no saved value yet (Check fields would read as 0), so fill those in.
	saved = set(
		frappe.db.sql_list("select field from `tabSingles` where doctype='Bee AI Settings' and value is not null and value != ''")
	)
	for k, v in defaults.items():
		if k not in saved:
			settings.set(k, v)
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)
