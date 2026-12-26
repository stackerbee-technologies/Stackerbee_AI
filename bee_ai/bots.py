"""Bee AI on WhatsApp and Telegram.

Messages arrive at a webhook, are checked (secret token / signature), and are answered in a background job
as the ERPNext user the sender is linked to, so the same permissions, daily limits and audit log apply.
Write actions still need a confirmation: the bot asks the user to reply YES or NO."""

import hashlib
import hmac
import json
import re
import secrets
from html import escape

import frappe
import requests
from frappe.utils import cint, get_url

from bee_ai import whatsapp
from bee_ai.engine import access as acc

TELEGRAM = "https://api.telegram.org"
SESSION_IDLE_HOURS = 6
LINK_CODE_SECONDS = 900
YES = {"yes", "y", "haan", "han", "ha", "ok", "confirm", "हाँ", "हां"}
NO = {"no", "n", "nahi", "nahin", "cancel", "नहीं"}
HELP = (
	"Ask me anything about your business data, e.g. 'sales this month' or 'unpaid invoices'.\n"
	"Send /new to start a new conversation."
)


# ─────────────────────────────────────────────────────────────────────────────
# Webhooks (public endpoints, checked before anything is done)
# ─────────────────────────────────────────────────────────────────────────────


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def whatsapp_webhook():
	settings = acc.get_settings()
	if frappe.request.method == "GET":
		# Meta checks the URL once with the verify token you typed in both places.
		args = frappe.request.args
		token = settings.get("whatsapp_verify_token")
		if args.get("hub.mode") == "subscribe" and token and args.get("hub.verify_token") == token:
			return _plain(args.get("hub.challenge") or "")
		return _plain("Forbidden", 403)

	if not (cint(settings.get("enable_whatsapp_bot")) and whatsapp.configured(settings)):
		return _plain("OK")
	raw = frappe.request.get_data() or b""
	secret = _password(settings, "whatsapp_app_secret")
	if secret:
		expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
		if not hmac.compare_digest(expected, frappe.request.headers.get("X-Hub-Signature-256") or ""):
			return _plain("Bad signature", 403)
	try:
		payload = json.loads(raw or b"{}")
	except ValueError:
		return _plain("OK")
	for entry in payload.get("entry") or []:
		for change in entry.get("changes") or []:
			for msg in (change.get("value") or {}).get("messages") or []:
				text = (msg.get("text") or {}).get("body") or (msg.get("button") or {}).get("text")
				if not text:
					continue
				# Meta retries until it gets a 200, so answer in the background and reply here at once.
				if frappe.cache().get_value(f"bee_ai:wa_seen:{msg.get('id')}"):
					continue
				frappe.cache().set_value(f"bee_ai:wa_seen:{msg.get('id')}", 1, expires_in_sec=86400)
				_enqueue("WhatsApp", str(msg.get("from") or ""), text)
	return _plain("OK")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def telegram_webhook():
	settings = acc.get_settings()
	secret = settings.get("telegram_webhook_secret")
	if not cint(settings.get("enable_telegram")) or not secret:
		return _plain("OK")
	if not hmac.compare_digest(secret, frappe.request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""):
		return _plain("Forbidden", 403)
	try:
		update = json.loads(frappe.request.get_data() or b"{}")
	except ValueError:
		return _plain("OK")
	msg = update.get("message") or {}
	chat = msg.get("chat") or {}
	text = msg.get("text")
	if text and chat.get("type") == "private":
		if frappe.cache().get_value(f"bee_ai:tg_seen:{update.get('update_id')}"):
			return _plain("OK")
		frappe.cache().set_value(f"bee_ai:tg_seen:{update.get('update_id')}", 1, expires_in_sec=86400)
		_enqueue("Telegram", str(chat.get("id")), text)
	return _plain("OK")


def _plain(text, status=200):
	from werkzeug.wrappers import Response

	return Response(str(text), status=status, mimetype="text/plain")


def _enqueue(channel, external_id, text):
	frappe.enqueue(
		"bee_ai.bots.handle_message",
		queue="short",
		timeout=180,
		channel=channel,
		external_id=external_id,
		text=str(text)[:2000],
		enqueue_after_commit=True,
	)


# ─────────────────────────────────────────────────────────────────────────────
# Answering
# ─────────────────────────────────────────────────────────────────────────────


def handle_message(channel, external_id, text):
	settings = acc.get_settings()
	text = (text or "").strip()
	command = text.split()[0].lower() if text else ""

	if channel == "Telegram" and command in ("/start", "/link") and len(text.split()) > 1:
		return _send(channel, external_id, _link_with_code(external_id, text.split()[1]), settings)

	user = linked_user(channel, external_id, settings)
	if not user:
		if channel == "Telegram":
			reply = (
				"Hi! To use this bot, open Bee AI in ERPNext and click 'Telegram' at the bottom of the chat sidebar.\n"
				f"Your Telegram chat ID is {external_id} (your administrator can also link it for you)."
			)
		else:
			reply = "This WhatsApp number is not linked to any ERPNext user. Ask your administrator to add it as your Mobile No."
		return _send(channel, external_id, reply, settings)

	previous = frappe.session.user
	frappe.set_user(user)
	try:
		reply = _answer(channel, external_id, user, text, command, settings)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Bee AI Bot", message=f"Bee AI {channel} bot failed\n{frappe.get_traceback()}")
		reply = "Sorry, something went wrong. Please try again."
	finally:
		frappe.set_user(previous)
	_send(channel, external_id, reply, settings)


def _answer(channel, external_id, user, text, command, settings):
	from bee_ai import api

	access = acc.get_user_access(user, settings)
	if not access["allowed"]:
		return access["reason"]
	session_key = f"bee_ai:bot_session:{channel}:{user}"
	pending_key = f"bee_ai:bot_pending:{channel}:{user}"

	if command in ("/start", "/help"):
		return f"Hi {frappe.utils.get_fullname(user)}! " + HELP
	if command == "/new":
		frappe.cache().delete_value(session_key)
		frappe.cache().delete_value(pending_key)
		return "Started a new conversation."

	pending = frappe.cache().get_value(pending_key)
	word = text.lower().strip(" .!")
	if pending and (word in YES or word in NO):
		frappe.cache().delete_value(pending_key)
		if word in NO:
			api.cancel_action(pending)
			return "Cancelled."
		try:
			result = api.confirm_action(pending)
		except Exception as e:
			frappe.clear_last_message()
			return f"Could not do it: {re.sub(r'<[^>]+>', '', str(e))[:200]}"
		link = get_url(result["url"]) if result.get("url") else ""
		ok = cint(result.get("ok", 1))
		head = result.get("message") or ""
		if ok and not head.startswith(("Done", "Ho gaya")):
			head = f"Done. {head} {result.get('name') or ''}".strip()
		lines = [head or "Not done."]
		if result.get("error"):
			lines.append(f"ERPNext: {result['error']}")
		if result.get("reason"):
			lines.append(f"Reason: {result['reason']}")
		lines += (result.get("failed") or [])[:5]
		if link:
			lines.append(link)
		return "\n".join(lines)

	session = frappe.cache().get_value(session_key)
	if session and not frappe.db.exists("Bee Chat Session", session):
		session = None
	res = api.answer_question(text, session=session, channel=channel)
	if res.get("session"):
		frappe.cache().set_value(session_key, res["session"], expires_in_sec=SESSION_IDLE_HOURS * 3600)
		if not session:
			frappe.db.set_value("Bee Chat Session", res["session"], "title", f"{channel}: {text[:50]}", update_modified=False)
	if res.get("error"):
		return res["error"]

	parts = [res.get("answer") or ""]
	for d in (res.get("displays") or [])[:2]:
		table = _table_text(d)
		if table:
			parts.append(table)
	if res.get("action"):
		action = res["action"]
		frappe.cache().set_value(pending_key, action["id"], expires_in_sec=1800)
		lines = [f"- {k}: {v}" for k, v in (action.get("values") or {}).items()][:8]
		parts.append(f"**{action.get('label')}**\n" + "\n".join(lines) + "\n\nReply YES to confirm or NO to cancel.")
	if res.get("displays"):
		parts.append(f"Charts and full tables: {get_url('/app/bee-ai')}")
	return "\n\n".join(p for p in parts if p)


def _table_text(display, max_rows=10):
	"""A small table as monospace text (chat apps have no tables)."""
	if display.get("type") == "file":
		return f"📄 {display.get('title') or 'Document'}: {get_url(display['url'])}" if display.get("url") else None
	cols = (display.get("columns") or [])[:4]
	rows = (display.get("rows") or [])[:max_rows]
	if not cols or not rows:
		return None

	def fmt(v):
		if isinstance(v, float):
			return f"{v:,.2f}".rstrip("0").rstrip(".")
		if isinstance(v, int):
			return f"{v:,}"
		return str(v if v is not None else "")[:22]

	grid = [[c["label"][:22] for c in cols]] + [[fmt(r.get(c["key"])) for c in cols] for r in rows]
	widths = [max(len(row[i]) for row in grid) for i in range(len(cols))]
	lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in grid]
	lines.insert(1, "-" * min(sum(widths) + 2 * (len(cols) - 1), 60))
	more = len(display.get("rows") or []) - len(rows)
	title = f"**{display['title']}**\n" if display.get("title") else ""
	return title + "```\n" + "\n".join(lines) + "\n```" + (f"\n…and {more} more rows" if more > 0 else "")


def _send(channel, external_id, text, settings):
	try:
		if channel == "Telegram":
			_telegram(settings, "sendMessage", chat_id=external_id, text=_telegram_html(text)[:4096], parse_mode="HTML", disable_web_page_preview=True)
		else:
			whatsapp.send_text(settings, external_id, whatsapp.to_whatsapp_text(text))
	except Exception as e:
		frappe.log_error(title="Bee AI Bot", message=f"Bee AI {channel} reply to {external_id} failed: {e}")


def _telegram_html(markdown):
	"""Telegram HTML: escape everything, then turn markdown bold/code back on."""
	text = escape(markdown or "", quote=False)
	text = re.sub(r"```\n?(.*?)```", lambda m: f"<pre>{m.group(1)}</pre>", text, flags=re.S)
	text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
	text = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", text, flags=re.M)
	text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
	return text


def _telegram(settings, method, **payload):
	token = _password(settings, "telegram_bot_token")
	if not token:
		frappe.throw("Add the Telegram Bot Token in Bee AI Settings first.")
	res = requests.post(f"{TELEGRAM}/bot{token}/{method}", json=payload, timeout=20)
	data = res.json() if res.content else {}
	if not data.get("ok"):
		raise Exception(f"Telegram {method} failed: {data.get('description') or res.status_code}")
	return data.get("result")


def _password(settings, field):
	try:
		return (settings.get_password(field, raise_exception=False) or "").strip()
	except Exception:
		return ""


# ─────────────────────────────────────────────────────────────────────────────
# Who is writing
# ─────────────────────────────────────────────────────────────────────────────


def linked_user(channel, external_id, settings):
	external_id = str(external_id or "").strip()
	if not external_id:
		return None
	if channel == "WhatsApp":
		external_id = whatsapp.normalize(external_id, settings) or external_id
	user = frappe.db.get_value("Bee AI Bot Link", {"channel": channel, "external_id": external_id, "enabled": 1}, "user")
	if not user and channel == "WhatsApp":
		user = _users_by_mobile(settings).get(external_id)
	if user and frappe.db.get_value("User", user, "enabled"):
		return user
	return None


def _users_by_mobile(settings):
	key = "bee_ai:users_by_mobile"
	mapping = frappe.cache().get_value(key)
	if mapping is None:
		mapping = {}
		for u in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User"}, fields=["name", "mobile_no", "phone"]):
			number = whatsapp.normalize(u.mobile_no or u.phone, settings)
			if number and number not in mapping:
				mapping[number] = u.name
		frappe.cache().set_value(key, mapping, expires_in_sec=600)
	return mapping


@frappe.whitelist()
def get_telegram_link():
	"""For the chat sidebar: a one-time link that connects the user's Telegram to their ERPNext login."""
	settings = acc.get_settings()
	if not cint(settings.get("enable_telegram")) or not settings.get("telegram_bot_username"):
		frappe.throw("Telegram is not set up. Ask your administrator.")
	if not acc.get_user_access(settings=settings)["allowed"]:
		frappe.throw("You do not have access to Bee AI.", frappe.PermissionError)
	code = secrets.token_hex(6)
	frappe.cache().set_value(f"bee_ai:tg_code:{code}", frappe.session.user, expires_in_sec=LINK_CODE_SECONDS)
	linked = frappe.db.exists("Bee AI Bot Link", {"channel": "Telegram", "user": frappe.session.user, "enabled": 1})
	return {"url": f"https://t.me/{settings.telegram_bot_username}?start={code}", "bot": settings.telegram_bot_username, "linked": bool(linked)}


def _link_with_code(chat_id, code):
	key = f"bee_ai:tg_code:{re.sub(r'[^0-9a-f]', '', code.lower())}"
	user = frappe.cache().get_value(key)
	if not user:
		return "This link has expired. Open Bee AI in ERPNext and click 'Connect Telegram' again."
	frappe.cache().delete_value(key)
	frappe.db.delete("Bee AI Bot Link", {"channel": "Telegram", "external_id": str(chat_id)})
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		frappe.get_doc({"doctype": "Bee AI Bot Link", "user": user, "channel": "Telegram", "external_id": str(chat_id), "enabled": 1}).insert(
			ignore_permissions=True
		)
		frappe.db.commit()
	finally:
		frappe.set_user(previous)
	return f"Connected to ERPNext as {frappe.utils.get_fullname(user)}. " + HELP


# ─────────────────────────────────────────────────────────────────────────────
# Setup (Bee AI Settings buttons)
# ─────────────────────────────────────────────────────────────────────────────


@frappe.whitelist()
def connect_telegram():
	frappe.only_for("System Manager")
	settings = frappe.get_single("Bee AI Settings")
	me = _telegram(settings, "getMe")
	secret = settings.get("telegram_webhook_secret") or secrets.token_urlsafe(24)
	url = get_url("/api/method/bee_ai.bots.telegram_webhook")
	_telegram(settings, "setWebhook", url=url, secret_token=secret, allowed_updates=["message"], drop_pending_updates=True)
	frappe.db.set_single_value("Bee AI Settings", {"telegram_webhook_secret": secret, "telegram_bot_username": me.get("username")})
	return {"bot": me.get("username"), "url": url}


@frappe.whitelist()
def whatsapp_webhook_url():
	frappe.only_for("System Manager")
	url = get_url("/api/method/bee_ai.bots.whatsapp_webhook")
	frappe.db.set_single_value("Bee AI Settings", "whatsapp_webhook_url", url)
	return url
