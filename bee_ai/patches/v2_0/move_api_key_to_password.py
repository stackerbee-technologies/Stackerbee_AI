import frappe
from frappe.utils.password import set_encrypted_password


def execute():
	"""v1 stored the AI API key in a plain Data field. Move it (and the TTS key) into encrypted storage."""
	for field in ("chatbot_api_key", "tts_openai_api_key"):
		raw = frappe.db.sql(
			"select value from `tabSingles` where doctype='Bee AI Settings' and field=%s", field
		)
		raw = raw[0][0] if raw else None
		if not raw or set(raw) == {"*"}:
			continue
		set_encrypted_password("Bee AI Settings", "Bee AI Settings", raw, field)
		frappe.db.sql(
			"update `tabSingles` set value=%s where doctype='Bee AI Settings' and field=%s",
			("*" * len(raw), field),
		)
