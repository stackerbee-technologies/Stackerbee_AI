"""Scheduled alerts: a saved question answered on schedule and sent to the recipients.
Runs hourly from the scheduler. Each alert runs as the user who created it, so it only sees what they may see."""

import re
from html import escape

import frappe
from frappe.utils import cint, getdate, now_datetime

from bee_ai.engine import access as acc

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def is_due(alert, now=None):
	now = now or now_datetime()
	if now.hour < cint(alert.send_at_hour):
		return False
	last = getdate(alert.last_run_on) if alert.last_run_on else None
	if last == now.date():
		return False
	if alert.frequency == "Weekly":
		return WEEKDAYS[now.weekday()] == (alert.weekday or "Monday")
	if alert.frequency == "Monthly":
		return now.day == min(max(cint(alert.day_of_month) or 1, 1), 28)
	return True


def run_due_alerts():
	settings = acc.get_settings()
	if not cint(settings.enabled) or not cint(settings.get("enable_alerts")):
		return
	alerts = frappe.get_all(
		"Bee AI Alert",
		filters={"enabled": 1},
		fields=["name", "frequency", "send_at_hour", "weekday", "day_of_month", "last_run_on"],
	)
	for a in alerts:
		if is_due(a):
			try:
				run_alert(a.name)
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				frappe.log_error(title="Bee AI Alert", message=f"Bee AI alert {a.name} failed\n{frappe.get_traceback()}")


def run_alert(name):
	from bee_ai.engine import agent
	from bee_ai.engine.llm import LLMError
	from bee_ai.reports import build_html, html_to_pdf, table_html

	alert = frappe.get_doc("Bee AI Alert", name)
	previous_user = frappe.session.user
	frappe.set_user(alert.owner)
	try:
		settings = acc.get_settings()
		access = acc.get_user_access(alert.owner, settings)
		if not access["allowed"] or not acc.feature_enabled("alerts", access, settings):
			return _finish(alert, "Skipped: the owner no longer has access to alerts.")
		remaining = acc.remaining_queries(access)
		if remaining is not None and remaining <= 0:
			return _finish(alert, "Skipped: the owner's daily question limit is used up.")
		try:
			result = agent.run(alert.question, settings=settings, access=access)
		except LLMError as e:
			return _finish(alert, f"Failed: {e}")
		usage = result.get("usage") or {}
		acc.record_usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
		from bee_ai import audit

		audit.log("Answered", alert.question, result=result, channel="Scheduled", action=f"Alert: {alert.title}", settings=settings)

		displays = [d for d in result.get("displays") or [] if d.get("type") == "table"]
		title = alert.title or alert.question[:140]
		company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")
		currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
		body = (frappe.utils.md_to_html(result["answer"]) or escape(result["answer"])) + "".join(
			table_html(d, currency) for d in displays[:3]
		)
		rows = [r for r in alert.recipients if r.user and frappe.db.get_value("User", r.user, "enabled")]
		if not alert.recipients:
			rows = [frappe._dict(user=alert.owner, whatsapp_number=None)]
		recipients = [r.user for r in rows]
		channel = alert.channel or "Email"
		by_email = channel in ("Email", "System Notification and Email", "Email and WhatsApp")
		by_whatsapp = channel in ("WhatsApp", "Email and WhatsApp")
		attach = alert.get("attach_pdf") is None or cint(alert.get("attach_pdf"))
		notes, sent = [], 0

		pdf = None
		filename = frappe.scrub(title)[:50] + ".pdf"
		# Charts go in the attached PDF: most mail apps do not show inline SVG, and WhatsApp shows no tables.
		if attach and (displays or (by_whatsapp and settings.get("whatsapp_template_name"))):
			pdf = html_to_pdf(build_html(title, result["answer"], displays, question=alert.question, settings=settings, for_pdf=True))

		if channel in ("System Notification", "System Notification and Email"):
			for u in recipients:
				frappe.get_doc(
					{
						"doctype": "Notification Log",
						"subject": escape(title),
						"email_content": body,
						"for_user": u,
						"from_user": alert.owner,
						"type": "Alert",
						"document_type": "Bee AI Alert",
						"document_name": alert.name,
					}
				).insert(ignore_permissions=True)
			sent = len(recipients)
		if by_email:
			emails = [e for e in (frappe.db.get_value("User", u, "email") for u in recipients) if e]
			emails += [e for e in re.split(r"[\s,;]+", alert.get("extra_emails") or "") if frappe.utils.validate_email_address(e)]
			emails = list(dict.fromkeys(emails))
			if emails:
				attachments = [{"fname": filename, "fcontent": pdf}] if pdf else None
				frappe.sendmail(recipients=emails, subject=title, message=body, attachments=attachments, delayed=True)
				sent = max(sent, len(emails))
		if by_whatsapp:
			from bee_ai import whatsapp

			numbers, missing = [], []
			for r in rows:
				number = whatsapp.normalize(r.whatsapp_number, settings) if r.get("whatsapp_number") else whatsapp.user_number(r.user, settings)
				(numbers.append(number) if number else missing.append(r.user))
			wa_sent, errors = whatsapp.send_report(settings, list(dict.fromkeys(numbers)), title, result["answer"], pdf, filename) if numbers else (0, [])
			sent = max(sent, wa_sent)
			if missing:
				notes.append("No WhatsApp number for " + ", ".join(missing[:5]))
			notes += errors[:3]
			if errors:
				frappe.log_error(title="Bee AI WhatsApp", message="\n".join(errors)[:2000])
		if notes:
			return _finish(alert, (" | ".join(notes) + "\n\n" + result["answer"])[:2000], sent=sent)
		return _finish(alert, result["answer"][:2000], sent=sent)
	finally:
		frappe.set_user(previous_user)


def _finish(alert, text, sent=0):
	frappe.db.set_value("Bee AI Alert", alert.name, {"last_run_on": now_datetime(), "last_result": text}, update_modified=False)
	return f"Sent to {sent}" if sent else text
