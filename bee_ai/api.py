"""Bee AI public API (whitelisted methods used by the chat UI)."""

import json
import time

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from bee_ai import audit
from bee_ai.engine import access as acc
from bee_ai.engine import agent, offline, tools
from bee_ai.engine.llm import LLMError
from bee_ai.reports import chart_palette


def _require_access():
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	if not access["allowed"]:
		frappe.throw(access["reason"], frappe.PermissionError)
	return settings, access


def _own_session(session):
	if not session or not frappe.db.exists("Bee Chat Session", session):
		frappe.throw(_("Conversation not found."), frappe.DoesNotExistError)
	owner = frappe.db.get_value("Bee Chat Session", session, "owner")
	if owner != frappe.session.user:
		frappe.throw(_("Not your conversation."), frappe.PermissionError)


@frappe.whitelist()
def get_boot():
	"""Everything the chat UI needs on load, in one call."""
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	return {
		"allowed": access["allowed"],
		"reason": access["reason"],
		"assistant_name": settings.assistant_name or "Bee AI",
		"welcome_message": settings.welcome_message or "",
		"remaining_today": acc.remaining_queries(access) if access["allowed"] else 0,
		"daily_limit": cint(access["daily_limit"]),
		"can_write": access["can_write"],
		"voice_input": bool(cint(settings.enable_voice_input) and access["can_voice"]),
		"voice_output": bool(cint(settings.enable_voice_output) and access["can_voice"]),
		"show_suggestions": bool(cint(settings.show_suggestions)),
		"show_floating_button": bool(cint(settings.show_floating_button)) if settings.meta.has_field("show_floating_button") else True,
		"is_admin": "System Manager" in frappe.get_roles(),
		"features": {
			f: acc.feature_enabled(f, access, settings)
			for f in ("reports", "predictions", "documents", "notifications", "alerts", "customization")
		}
		if access["allowed"]
		else {},
		"brand_color": settings.get("brand_color") or "",
		"chart_palette": chart_palette(settings),
		"saved_prompts": _flag(settings, "enable_saved_prompts"),
		"ask_feedback": _flag(settings, "enable_feedback"),
		"streaming": _flag(settings, "enable_streaming"),
		"uploads": bool(access["allowed"] and acc.feature_enabled("uploads", access, settings)),
		"max_upload_mb": cint(settings.get("max_upload_mb")) or 5,
		"telegram": bool(cint(settings.get("enable_telegram")) and settings.get("telegram_bot_username")),
		"voice_language": settings.get("voice_language") or "en-IN",
		"voice_switch": _flag(settings, "voice_language_switch"),
		"logo": settings.get("assistant_logo") or "",
		"chat_background": chat_background(settings),
		"starters": [
			{"title": r.title or r.prompt[:40], "prompt": r.prompt} for r in (settings.get("starter_prompts") or []) if r.prompt
		][:8],
	}


@frappe.whitelist(methods=["POST"])
def upload_file():
	"""Attach an Excel, CSV, PDF or text file to ask about it (or import it). Saved as a private file of the user."""
	from bee_ai.engine import files

	settings, access = _require_access()
	if not acc.feature_enabled("uploads", access, settings):
		frappe.throw(_("Attaching files is turned off for you."), frappe.PermissionError)
	f = frappe.request.files.get("file") if frappe.request and frappe.request.files else None
	if not f:
		frappe.throw(_("No file received."))
	return files.save_upload(f.filename, f.stream.read(), settings)


@frappe.whitelist()
def send_message(message, session=None, file=None):
	"""Ask one question. Saves the question and answer in the user's conversation.
	file: a File the user attached with upload_file; the question is then about that file."""
	return answer_question(message, session=session, file=file)


def answer_question(message, session=None, file=None, channel="Web"):
	"""The answer pipeline shared by the chat window and the WhatsApp/Telegram bots (which run as the linked user)."""
	started = time.monotonic()
	settings, access = _require_access()
	message = (message or "").strip()
	if not message:
		frappe.throw(_("Please type a question."))
	if len(message) > 4000:
		frappe.throw(_("Your message is too long. Please keep it under 4000 characters."))

	file_label = None
	if file:
		if not acc.feature_enabled("uploads", access, settings):
			frappe.throw(_("Attaching files is turned off for you."), frappe.PermissionError)
		file_label = frappe.db.get_value("File", file, "file_name")
		if not file_label:
			frappe.throw(_("The attached file was not found. Please attach it again."))

	remaining = acc.remaining_queries(access)
	if remaining is not None and remaining <= 0:
		audit.log("Limit Reached", message, session=session, settings=settings, channel=channel)
		return {
			"session": session,
			"error": _("You have used all {0} questions for today. Your limit resets tomorrow.").format(access["daily_limit"]),
			"remaining_today": 0,
		}

	if session:
		_own_session(session)
	else:
		title = message.replace("\n", " ")[:60]
		sess = frappe.get_doc({"doctype": "Bee Chat Session", "title": title}).insert(ignore_permissions=True)
		session = sess.name

	history = frappe.get_all(
		"Bee Chat Message",
		filters={"session": session},
		fields=["role", "content", "data_json"],
		order_by="creation desc",
		limit_page_length=max(cint(settings.history_turns), 0) * 2,
	)[::-1]
	for h in history:
		h["content"] = (h.get("content") or "") + _action_outcome(h.pop("data_json", None))

	user_msg = _save_message(session, "user", message, meta={"file": file_label} if file_label else None)

	key = agent.cache_key(message, history)
	# Answers about an attached file are never reused: the same question may be about another file.
	use_cache = cint(settings.cache_minutes) and not file
	cached = frappe.cache().get_value(key, expires=True) if use_cache else None
	offline_mode = _offline_mode(settings)
	try:
		if cached:
			result = cached
			result["usage"] = {"prompt_tokens": 0, "completion_tokens": 0}
		elif offline_mode == "Always" and not file:
			result = offline.answer(message, settings, access, always=True)
		else:
			result = agent.run(message, history=history, session=session, settings=settings, access=access, file=file)
			# Never replay answers about creating/changing data: permissions or the record may have changed since.
			wrote = any(str(t.get("tool") or "").startswith(("prepare_", "zoho_prepare")) for t in result.get("trace") or [])
			if use_cache and not result.get("action") and not wrote:
				frappe.cache().set_value(key, result, expires_in_sec=cint(settings.cache_minutes) * 60)
	except tools.ToolError as e:
		return {"session": session, "error": str(e), "user_message": user_msg}
	except LLMError as e:
		result = None
		if offline_mode == "When AI is unavailable" and not file:
			# No AI could answer (out of quota, key rejected, down): answer common data questions without it.
			try:
				result = offline.answer(message, settings, access, ai_error=str(e))
			except Exception:
				frappe.log_error(title="Bee AI Offline", message=frappe.get_traceback())
		if not result:
			audit.log("Error", message, session=session, error=str(e), settings=settings, seconds=time.monotonic() - started, channel=channel)
			frappe.db.commit()
			return {"session": session, "error": str(e), "user_message": user_msg}

	usage = result.get("usage") or {}
	acc.record_usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

	displays = result.get("displays")
	if displays is None and result.get("display"):
		displays = [result["display"]]
	is_offline = bool(result.get("offline"))
	meta = {"displays": displays or [], "action": result.get("action"), "suggestions": result.get("suggestions"), "cached": bool(cached)}
	if is_offline and _flag(settings, "show_offline_badge"):
		meta["offline"] = True
	if cint(settings.show_debug_details):
		meta["trace"] = result.get("trace")
	bot_msg = _save_message(
		session,
		"assistant",
		result["answer"],
		meta=meta,
		tokens=usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0),
	)
	frappe.db.set_value("Bee Chat Session", session, "last_message_on", now_datetime(), update_modified=True)
	status = "From Cache" if cached else "Answered"
	if is_offline:
		status = "Offline Answer" if result.get("offline_matched") else "Offline No Match"
	audit.log(
		status,
		message,
		result=result,
		session=session,
		message=bot_msg,
		action=(result.get("action") or {}).get("label"),
		settings=settings,
		seconds=time.monotonic() - started,
		channel=channel,
	)

	return {
		"session": session,
		"session_title": frappe.db.get_value("Bee Chat Session", session, "title"),
		"user_message": user_msg,
		"message": bot_msg,
		"answer": result["answer"],
		"suggestions": result.get("suggestions") or [],
		"displays": meta["displays"],
		"action": result.get("action"),
		"trace": meta.get("trace"),
		"remaining_today": acc.remaining_queries(access),
		"cached": bool(cached),
		"offline": bool(meta.get("offline")),
	}


def _offline_mode(settings):
	"""Off, When AI is unavailable (the default) or Always."""
	mode = settings.get("offline_mode") or "When AI is unavailable"
	return "Always" if mode.startswith("Always") else mode


def _save_message(session, role, content, meta=None, tokens=0):
	doc = frappe.get_doc(
		{
			"doctype": "Bee Chat Message",
			"session": session,
			"role": role,
			"content": content,
			"data_json": json.dumps(meta, default=str) if meta else None,
			"tokens_used": tokens,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


@frappe.whitelist()
def get_sessions(limit=40, search=None):
	filters = {"owner": frappe.session.user}
	if search:
		filters["title"] = ["like", f"%{search}%"]
	return frappe.get_all(
		"Bee Chat Session",
		filters=filters,
		fields=["name", "title", "modified"],
		order_by="modified desc",
		limit_page_length=min(cint(limit) or 40, 200),
	)


@frappe.whitelist()
def get_messages(session, limit=100):
	_own_session(session)
	rows = frappe.get_all(
		"Bee Chat Message",
		filters={"session": session},
		fields=["name", "role", "content", "creation", "user_reaction", "data_json"],
		order_by="creation asc",
		limit_page_length=min(cint(limit) or 100, 500),
	)
	for r in rows:
		meta = {}
		if r.get("data_json"):
			try:
				meta = json.loads(r["data_json"]) or {}
			except Exception:
				meta = {}
		if isinstance(meta, list):
			# Messages saved by v1 stored the raw rows.
			keys = list(meta[0].keys()) if meta and isinstance(meta[0], dict) else []
			meta = {"displays": [{"type": "table", "columns": [{"key": k, "label": k.replace("_", " ").title(), "fieldtype": "Data"} for k in keys], "rows": meta}]} if keys else {}
		r.pop("data_json", None)
		if r["content"] and r["content"].lstrip().startswith("<"):
			# v1 stored messages as HTML.
			r["content"] = frappe.utils.strip_html(r["content"]).strip()
		r["displays"] = meta.get("displays") or ([meta["display"]] if meta.get("display") else [])
		r["suggestions"] = meta.get("suggestions") or []
		r["file"] = meta.get("file")
		r["action"] = meta.get("action")
		r["trace"] = meta.get("trace")
		r["cached"] = meta.get("cached")
		r["offline"] = meta.get("offline")
	return {"title": frappe.db.get_value("Bee Chat Session", session, "title"), "messages": rows}


@frappe.whitelist()
def rename_session(session, title):
	_own_session(session)
	frappe.db.set_value("Bee Chat Session", session, "title", (title or "").strip()[:140] or "Chat")
	return True


@frappe.whitelist()
def delete_session(session):
	_own_session(session)
	frappe.db.delete("Bee Chat Message", {"session": session})
	frappe.delete_doc("Bee Chat Session", session, ignore_permissions=True)
	return True


@frappe.whitelist()
def clear_session(session):
	_own_session(session)
	frappe.db.delete("Bee Chat Message", {"session": session})
	return True


@frappe.whitelist()
def set_reaction(message, reaction=None, note=None):
	"""Thumbs up/down on an answer. A thumbs down can carry a note on what was wrong, which admins review."""
	if reaction not in (None, "", "thumbsup", "thumbsdown"):
		frappe.throw(_("Invalid reaction"))
	session = frappe.db.get_value("Bee Chat Message", message, "session")
	_own_session(session)
	values = {"user_reaction": reaction or None}
	if reaction == "thumbsdown":
		values["feedback_status"] = "Open"
		if note is not None:
			values["feedback_note"] = (note or "").strip()[:1000] or None
	else:
		values.update(feedback_status=None, feedback_note=None)
	frappe.db.set_value("Bee Chat Message", message, values)
	# A wrong answer must not be served again from the cache.
	if reaction == "thumbsdown":
		_drop_cached_answer(message)
	return True


def _drop_cached_answer(message):
	row = frappe.db.get_value("Bee Chat Message", message, ["session", "creation"], as_dict=True)
	if not row:
		return
	earlier = frappe.get_all(
		"Bee Chat Message",
		filters={"session": row.session, "creation": ["<", row.creation]},
		fields=["role", "content"],
		order_by="creation desc",
		limit_page_length=8,
	)[::-1]
	question = next((m.content for m in reversed(earlier) if m.role == "user"), None)
	if question:
		history = earlier[: max(len(earlier) - 1, 0)]
		frappe.cache().delete_value(agent.cache_key(question, history))


@frappe.whitelist()
def get_saved_prompts():
	settings = acc.get_settings()
	if not _flag(settings, "enable_saved_prompts"):
		return []
	return frappe.get_all(
		"Bee AI Saved Prompt",
		filters={"owner": frappe.session.user},
		fields=["name", "title", "prompt"],
		order_by="use_count desc, modified desc",
		limit_page_length=50,
	)


@frappe.whitelist(methods=["POST"])
def save_prompt(prompt, title=None):
	settings, _access = _require_access()
	if not _flag(settings, "enable_saved_prompts"):
		frappe.throw(_("Saved questions are turned off."))
	prompt = (prompt or "").strip()[:1000]
	if not prompt:
		frappe.throw(_("Nothing to save."))
	existing = frappe.db.get_value("Bee AI Saved Prompt", {"owner": frappe.session.user, "prompt": prompt}, "name")
	if existing:
		return existing
	doc = frappe.get_doc(
		{"doctype": "Bee AI Saved Prompt", "title": (title or prompt).strip()[:60], "prompt": prompt}
	).insert(ignore_permissions=True)
	return doc.name


@frappe.whitelist(methods=["POST"])
def delete_saved_prompt(name):
	if frappe.db.get_value("Bee AI Saved Prompt", name, "owner") != frappe.session.user:
		frappe.throw(_("Not your saved question."), frappe.PermissionError)
	frappe.delete_doc("Bee AI Saved Prompt", name, ignore_permissions=True)
	return True


@frappe.whitelist(methods=["POST"])
def used_saved_prompt(name):
	if frappe.db.get_value("Bee AI Saved Prompt", name, "owner") == frappe.session.user:
		frappe.db.sql("update `tabBee AI Saved Prompt` set use_count = use_count + 1 where name = %s", name)
	return True


def chat_background(settings):
	"""Bottom background image of the chat (Settings > Appearance); None when switched off."""
	if not _flag(settings, "chat_background"):
		return None
	opacity = settings.get("chat_background_opacity")
	return {
		"url": settings.get("chat_background_image") or "/assets/bee_ai/images/chat_background.webp",
		"opacity": min(max(cint(opacity) if opacity not in (None, "") else 100, 0), 100) / 100,
		"panel": bool(cint(settings.get("chat_background_in_panel"))),
	}


def _flag(settings, field):
	"""Check fields added in an upgrade read as None until saved; their default is on."""
	value = settings.get(field)
	return value is None or bool(cint(value))


def _action_outcome(data_json):
	"""What happened to a confirm card, so the AI knows in the next question (e.g. 'it was submitted')."""
	if not data_json or '"action"' not in data_json:
		return ""
	try:
		action = (json.loads(data_json) or {}).get("action") or {}
	except Exception:
		return ""
	state, res = action.get("state"), action.get("result") or {}
	if state == "done":
		return f"\n[User confirmed: {action.get('label')}. Result: {res.get('message') or 'done'}]"
	if state == "failed":
		return f"\n[User confirmed: {action.get('label')}. It FAILED: {res.get('error') or ''} {res.get('reason') or ''}]"
	if state == "cancelled":
		return f"\n[User cancelled: {action.get('label')}]"
	return f"\n[Waiting for the user to confirm: {action.get('label')}]" if action.get("label") else ""


@frappe.whitelist(methods=["POST"])
def confirm_action(action_id, message=None):
	"""Run a confirmed action. Never raises for ERPNext errors: the result says ok 0 with ERPNext's message and a reason,
	and nothing is saved (the whole action is rolled back)."""
	_require_access()
	pending = frappe.cache().get_value(f"bee_ai:action:{action_id}", expires=True) or {}
	frappe.db.savepoint("bee_action")
	try:
		result = tools.execute_action(action_id)
	except Exception as e:
		frappe.db.rollback(save_point="bee_action")
		if not pending or pending.get("user") != frappe.session.user:
			frappe.clear_last_message()
			result = {"ok": 0, "message": _("This confirmation has expired. Please ask again."), "error": "", "reason": ""}
		else:
			result = tools.failure_result(e, pending)
	ok = cint(result.get("ok", 1))
	audit.log(
		"Action Confirmed" if ok else "Action Failed",
		_action_label(pending),
		action=f"{result.get('message') or ''} {result.get('doctype') or ''} {result.get('name') or ''}".strip(),
		error=None if ok else f"{result.get('error') or ''} {result.get('reason') or ''}".strip(),
		message=message,
	)
	if message:
		session = frappe.db.get_value("Bee Chat Message", message, "session")
		if session and frappe.db.get_value("Bee Chat Session", session, "owner") == frappe.session.user:
			_mark_action(message, "done" if ok else "failed", result)
	return result


@frappe.whitelist(methods=["POST"])
def cancel_action(action_id, message=None):
	pending = frappe.cache().get_value(f"bee_ai:action:{action_id}", expires=True) or {}
	frappe.cache().delete_value(f"bee_ai:action:{action_id}")
	if pending.get("user") == frappe.session.user:
		audit.log("Action Cancelled", _action_label(pending), message=message)
	if message:
		session = frappe.db.get_value("Bee Chat Message", message, "session")
		if session and frappe.db.get_value("Bee Chat Session", session, "owner") == frappe.session.user:
			_mark_action(message, "cancelled")
	return True


def _action_label(pending):
	if pending.get("kind") in (None, "doc"):
		return f"{(pending.get('op') or 'change').title()} {pending.get('doctype') or ''} {pending.get('name') or ''}".strip()
	return {
		"notification": "Send notification",
		"alert": "Schedule alert",
		"customization": f"Change form {pending.get('doctype') or ''}",
		"import": f"Import into {pending.get('doctype') or ''}",
	}.get(
		pending.get("kind"), pending.get("kind")
	).strip()


def _mark_action(message, state, result=None):
	raw = frappe.db.get_value("Bee Chat Message", message, "data_json")
	try:
		meta = json.loads(raw) if raw else {}
	except Exception:
		meta = {}
	if meta.get("action"):
		meta["action"]["state"] = state
		if result:
			meta["action"]["result"] = result
		frappe.db.set_value("Bee Chat Message", message, "data_json", json.dumps(meta, default=str))


@frappe.whitelist()
def test_connection():
	"""Settings page button: one tiny request to each AI provider (main and backups) to check key, endpoint and model."""
	frappe.only_for("System Manager")
	from bee_ai.engine import llm

	settings = frappe.get_doc("Bee AI Settings")
	providers = llm.get_providers(settings)
	if not providers:
		return {"ok": False, "message": _("No AI has an API key yet. Add one under General > AI Model or Backup & Offline.")}
	llm.clear_down_providers()
	lines, ok = [], True
	for p in providers:
		name = f"{p.label} ({p.chatbot_model})"
		try:
			res = llm._chat_one([{"role": "user", "content": "Reply with the single word OK."}], p, max_tokens=5)
			reply = (res["message"].get("content") or "").strip()[:40]
			lines.append(f"✔ {name}: connected in {res.get('seconds')}s. Model replied: {reply}")
		except LLMError as e:
			ok = False
			lines.append(f"✘ {name}: {e}")
	return {"ok": ok, "message": "\n".join(lines)}
