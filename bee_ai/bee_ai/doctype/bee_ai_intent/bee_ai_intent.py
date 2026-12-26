# Copyright (c) 2026, Bee AI and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document

RESULT_NEEDS = {"Top List": "group_by"}


class BeeAIIntent(Document):
	def validate(self):
		if not frappe.db.exists("DocType", self.document_type):
			frappe.throw(_("DocType {0} not found.").format(self.document_type))
		if self.filters:
			try:
				value = json.loads(self.filters)
			except ValueError:
				frappe.throw(_("Fixed Filters must be valid JSON, e.g. [[\"status\", \"=\", \"Open\"]]."))
			if not isinstance(value, (list, dict)):
				frappe.throw(_("Fixed Filters must be a JSON list."))
		field = RESULT_NEEDS.get(self.result_type)
		if field and not self.get(field):
			frappe.throw(_("{0} is needed for answer type {1}.").format(self.meta.get_label(field), self.result_type))
		if self.result_type == "Trend" and not self.date_field:
			frappe.throw(_("Date Field is needed for a Trend."))

	def on_update(self):
		from bee_ai.engine.offline import clear_cache

		clear_cache()

	def on_trash(self):
		# A ready question the administrator deleted must not come back on the next update.
		if self.intent_key:
			deleted = set(json.loads(frappe.db.get_default("bee_ai_deleted_intents") or "[]"))
			deleted.add(self.intent_key)
			frappe.db.set_default("bee_ai_deleted_intents", json.dumps(sorted(deleted)))
		self.on_update()
