"""Audit log: one row per question (and per confirmed or cancelled action), when switched on in Bee AI Settings."""

import frappe
from frappe.utils import add_days, cint, nowdate

from bee_ai.engine import access as acc

STATUSES = {"Answered", "From Cache", "Offline Answer", "Offline No Match", "Error", "Limit Reached", "Action Confirmed", "Action Failed", "Action Cancelled"}


def enabled(settings=None):
	settings = settings or acc.get_settings()
	# New Check fields read as 0 until saved once, so treat "never set" as on (the default).
	value = settings.get("enable_audit_log")
	return value is None or bool(cint(value))


def log(status, question=None, result=None, session=None, message=None, error=None, action=None, channel="Web", user=None, settings=None, seconds=None):
	"""Never let logging break an answer."""
	try:
		if not enabled(settings):
			return
		trace = (result or {}).get("trace") or []
		usage = (result or {}).get("usage") or {}
		lookups = [t for t in trace if t.get("tool") != "AI"]
		doctypes = sorted({str(t["args"].get("doctype")) for t in lookups if isinstance(t.get("args"), dict) and t["args"].get("doctype")})
		if seconds is None:
			seconds = sum(float((t.get("args") or {}).get("seconds") or 0) for t in trace if t.get("tool") == "AI")
		doc = frappe.get_doc(
			{
				"doctype": "Bee AI Audit Log",
				"user": user or frappe.session.user,
				"status": status if status in STATUSES else "Answered",
				"question": (question or "")[:2000],
				"error": (error or "")[:1000] or None,
				"session": session,
				"message": message,
				"channel": channel,
				"model": (result or {}).get("model"),
				"doctypes_read": ", ".join(doctypes)[:2000] or None,
				"tools_used": "\n".join(
					f"{'✓' if t.get('ok') else '✗'} {t.get('tool')} {frappe.as_json(t.get('args'), indent=None)[:200]}" for t in lookups
				)[:4000]
				or None,
				"action": (action or "")[:1000] or None,
				"prompt_tokens": cint(usage.get("prompt_tokens")),
				"completion_tokens": cint(usage.get("completion_tokens")),
				"seconds": round(seconds, 1),
			}
		)
		doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="Bee AI Audit Log", message=frappe.get_traceback())


def delete_old_entries():
	"""Daily: remove audit rows older than the retention set in Bee AI Settings."""
	settings = acc.get_settings()
	days = cint(settings.get("audit_log_days"))
	if days <= 0:
		return
	frappe.db.delete("Bee AI Audit Log", {"creation": ["<", add_days(nowdate(), -days)]})
