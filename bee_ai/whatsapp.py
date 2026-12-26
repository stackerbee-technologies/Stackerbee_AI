"""Sending through Meta's WhatsApp Cloud API. Credentials live in Bee AI Settings (the token in a Password field)."""

import re

import frappe
import requests
from frappe.utils import cint

GRAPH = "https://graph.facebook.com/v21.0"


class WhatsAppError(Exception):
	pass


def configured(settings):
	return bool(cint(settings.get("enable_whatsapp")) and settings.get("whatsapp_phone_number_id") and _token(settings))


def _token(settings):
	try:
		return (settings.get_password("whatsapp_access_token", raise_exception=False) or "").strip()
	except Exception:
		return ""


def normalize(number, settings):
	"""'+91 98765-43210', '098765 43210' and '9876543210' all become '919876543210'."""
	digits = re.sub(r"\D", "", str(number or ""))
	if not digits:
		return None
	digits = digits.lstrip("0")
	if len(digits) == 10:
		digits = re.sub(r"\D", "", settings.get("whatsapp_default_country_code") or "91") + digits
	return digits if 10 < len(digits) <= 15 else None


def user_number(user, settings):
	mobile, phone = frappe.db.get_value("User", user, ["mobile_no", "phone"]) or (None, None)
	return normalize(mobile or phone, settings)


def to_whatsapp_text(markdown):
	"""WhatsApp uses *bold* and has no tables or headings."""
	text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", markdown or "")
	text = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", text, flags=re.M)
	text = re.sub(r"^\s*\|?\s*:?-{3,}.*$", "", text, flags=re.M)
	text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
	return re.sub(r"\n{3,}", "\n\n", text).strip()[:4000]


def _call(settings, path, **kw):
	url = f"{GRAPH}/{settings.whatsapp_phone_number_id}/{path}"
	try:
		res = requests.post(url, headers={"Authorization": f"Bearer {_token(settings)}"}, timeout=30, **kw)
	except Exception as e:
		raise WhatsAppError(f"Could not reach WhatsApp: {e}")
	if res.status_code >= 300:
		try:
			err = res.json().get("error") or {}
			detail = err.get("error_user_msg") or err.get("message") or res.text[:200]
		except Exception:
			detail = res.text[:200]
		raise WhatsAppError(f"WhatsApp error {res.status_code}: {detail}")
	return res.json()


def upload_media(settings, content, filename, mime="application/pdf"):
	data = _call(
		settings,
		"media",
		files={"file": (filename, content, mime)},
		data={"messaging_product": "whatsapp", "type": mime},
	)
	return data.get("id")


def send_text(settings, to, text):
	return _call(
		settings,
		"messages",
		json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4096], "preview_url": False}},
	)


def send_document(settings, to, media_id, filename, caption=None):
	doc = {"id": media_id, "filename": filename}
	if caption:
		doc["caption"] = caption[:1024]
	return _call(settings, "messages", json={"messaging_product": "whatsapp", "to": to, "type": "document", "document": doc})


def send_template(settings, to, title, media_id=None, filename=None):
	components = []
	if media_id:
		components.append({"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": filename}}]})
	components.append({"type": "body", "parameters": [{"type": "text", "text": re.sub(r"\s+", " ", title)[:200]}]})
	return _call(
		settings,
		"messages",
		json={
			"messaging_product": "whatsapp",
			"to": to,
			"type": "template",
			"template": {
				"name": settings.whatsapp_template_name.strip(),
				"language": {"code": (settings.get("whatsapp_template_language") or "en").strip()},
				"components": components,
			},
		},
	)


def send_report(settings, numbers, title, answer, pdf=None, filename=None):
	"""Send a scheduled report to each number. Returns (sent_count, errors)."""
	if not configured(settings):
		return 0, ["WhatsApp is not set up in Bee AI Settings."]
	media_id = None
	if pdf:
		try:
			media_id = upload_media(settings, pdf, filename or "report.pdf")
		except WhatsAppError as e:
			return 0, [str(e)]
	sent, errors = 0, []
	text = to_whatsapp_text(f"**{title}**\n\n{answer}")
	for to in numbers:
		try:
			if settings.get("whatsapp_template_name"):
				send_template(settings, to, title, media_id, filename)
			else:
				# Free-form messages only reach people who wrote to this number in the last 24 hours.
				send_text(settings, to, text)
				if media_id:
					send_document(settings, to, media_id, filename)
			sent += 1
		except WhatsAppError as e:
			errors.append(f"{to}: {e}")
	return sent, errors
