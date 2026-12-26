# Copyright (c) 2026, Bee AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class BeeAISettings(Document):
	def validate(self):
		for field in (
			"default_daily_limit",
			"history_turns",
			"max_rows_to_ai",
			"max_rows_display",
			"max_tool_rounds",
			"cache_minutes",
			"max_tokens",
		):
			if cint(self.get(field)) < 0:
				frappe.throw(_("{0} cannot be negative.").format(self.meta.get_label(field)))
		if cint(self.max_tool_rounds) > 12:
			self.max_tool_rounds = 12
		if cint(self.history_turns) > 10:
			self.history_turns = 10

		seen = set()
		for row in self.doctype_rules or []:
			if row.document_type in seen:
				frappe.throw(_("Row {0}: {1} is listed twice in DocType Permissions.").format(row.idx, row.document_type))
			seen.add(row.document_type)
		if self.chatbot_endpoint and not self.chatbot_endpoint.strip().startswith(("https://", "http://")):
			frappe.throw(_("API Endpoint URL must start with https://"))
		for row in self.get("ai_providers") or []:
			row.endpoint = (row.endpoint or "").strip()
			if row.endpoint and not row.endpoint.startswith(("https://", "http://")):
				frappe.throw(_("Backup AI Providers row {0}: API Endpoint URL must start with https:// or http://").format(row.idx))
		if cint(self.get("provider_cooldown_minutes")) < 0:
			frappe.throw(_("Skip a Failed AI for (minutes) cannot be negative."))
		self.validate_zoho()

	def validate_zoho(self):
		if cint(self.get("zoho_max_records")) < 0:
			frappe.throw(_("Max Zoho Records per Question cannot be negative."))
		seen = set()
		for row in self.get("zoho_rules") or []:
			row.module = (row.module or "").strip()
			key = (row.product, row.module.lower())
			if key in seen:
				frappe.throw(_("Row {0}: {1} {2} is listed twice in Zoho Module Rules.").format(row.idx, row.product, row.module))
			seen.add(key)
		if self.is_new() or not self.get("zoho_connected_as"):
			return
		# A token belongs to one region and one Zoho client; after changing either, connect again.
		if self.has_value_changed("zoho_data_center") or self.has_value_changed("zoho_client_id"):
			self.zoho_refresh_token = ""
			self.zoho_connected_as = ""
			self.zoho_api_domain = ""
			self.zoho_accounts_server = ""
			frappe.cache().delete_value("bee_ai:zoho_access_token")
			frappe.msgprint(_("Zoho Data Center or Client ID changed. Please click Zoho > Connect Zoho again."))

	def on_update(self):
		from bee_ai.engine.llm import clear_down_providers

		frappe.cache().delete_value("bee_ai:doctype_index")
		# Keys or models may have been fixed: try every AI again.
		clear_down_providers()
