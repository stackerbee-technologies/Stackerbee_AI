# Copyright (c) 2026, Bee AI and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from bee_ai.engine import access as acc


class BeeAIAlert(Document):
	def validate(self):
		settings = acc.get_settings()
		access = acc.get_user_access(settings=settings)
		if not acc.feature_enabled("alerts", access, settings):
			frappe.throw(_("Scheduled alerts are not enabled for you in Bee AI Settings."), frappe.PermissionError)
		self.send_at_hour = min(max(cint(self.send_at_hour), 0), 23)
		self.day_of_month = min(max(cint(self.day_of_month) or 1, 1), 28)
		if not self.recipients:
			self.append("recipients", {"user": frappe.session.user})
		if not self.title:
			self.title = (self.question or "")[:140]

	@frappe.whitelist()
	def run_now(self):
		from bee_ai.alerts import run_alert

		self.check_permission("write")
		return run_alert(self.name)
