"""The tool-calling loop: the model decides which data to fetch, the tools fetch it with the user's permissions,
and the model writes a short answer from the real numbers."""

import hashlib
import json
import re
import time

import frappe
from frappe.utils import cint, nowdate

from bee_ai.engine import access as acc
from bee_ai.engine import features, files, llm, tools

COMMON_DOCTYPES = (
	"Sales Invoice, Sales Order, Quotation, Delivery Note, Customer, Lead, Opportunity, "
	"Purchase Invoice, Purchase Order, Purchase Receipt, Supplier, Payment Entry, Journal Entry, "
	"Item, Bin (stock qty per warehouse: actual_qty, projected_qty), Stock Ledger Entry, Warehouse, "
	"Employee, Attendance, Leave Application, Salary Slip, Project, Task, ToDo"
)

# The whole answer must finish before the web server gives up on the request (bench default: 120 s).
TIME_BUDGET = 110
# Leave at least this much time for the final answer once data has been gathered.
FINAL_ANSWER_RESERVE = 25

SUGGESTION_MARKER = re.compile(r"^\s*\**\s*suggestions?\s*\**\s*:?\s*\**\s*$", re.I | re.M)


def _company_info():
	company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")
	currency = None
	if company:
		currency = frappe.get_cached_value("Company", company, "default_currency")
	currency = currency or frappe.defaults.get_global_default("currency") or ""
	start, end = tools._fiscal_year_dates()
	fy = f"{start} to {end}"
	return company, currency, fy


# Tools beyond the basic read tools are offered only when the question asks for them.
# Every tool schema is sent with every AI call, so this keeps most questions to the six read tools.
# Words cover English and Hinglish; matching is on word starts, so "notif" matches "notification".
TOOL_INTENTS = {
	"find_report": r"report|ledger|ageing|aging|receivable|payable|balance|statement|trial|profit|p&l|gst|register|summary",
	"run_report": r"report|ledger|ageing|aging|receivable|payable|balance|statement|trial|profit|p&l|gst|register|summary",
	"prepare_document": r"creat|add|make|new|updat|chang|edit|set|mark|clos|assign|modif|delet|cancel|submit|draft|bana|badal|daal|kar do|kardo",
	"prepare_submit": r"submit|post|finali|approv|jama|kar do|kardo",
	"forecast": r"predict|forecast|expect|estimat|projection|future|next|upcoming|anuman|andaz|agl|aane|hoga|hogi|honge",
	"prepare_notification": r"notif|messag|send|inform(?!ation)|remind|alert|bhej|suchit|sandesh|whatsapp|mail",
	"prepare_alert": r"every|daily|weekly|monthly|schedul|roz|har |each|automatic",
	"generate_document": r"letter|document|pdf|write|reminder|likh|patra|notice|draft|certificat|mail",
	"prepare_customization": r"field|form|customi|hide|unhide|renam|label|mandator|requir|column|list view|chupa",
}


def select_tools(schemas, question, history=None):
	"""Keep the read tools, plus any extra tool whose intent words appear in this or the previous question."""
	prev = next((m.get("content") or "" for m in reversed(history or []) if m.get("role") == "user"), "")
	text = f" {question} {prev} ".lower()
	keep = []
	for t in schemas:
		name = t["function"]["name"]
		pattern = TOOL_INTENTS.get(name)
		if not pattern or re.search(r"(?<![a-z])(?:" + pattern + ")", text):
			keep.append(t)
	return keep


def build_system_prompt(ctx, offered=None):
	"""offered: names of the tools sent with this question (rules for other tools are left out to save tokens)."""
	s = ctx.settings
	name = s.assistant_name or "Bee AI"
	company, currency, fy = _company_info()
	user_name = frappe.utils.get_fullname(ctx.user)
	offered = set(offered) if offered is not None else None

	def has(tool):
		return offered is None or tool in offered

	lines = [
		f"You are {name}, an assistant inside ERPNext for {company or 'the company'}.",
		f"Today: {nowdate()}. Fiscal year: {fy}. Currency: {currency}. User: {user_name}.",
		"RULES:",
		"- Use the tools for any business data. Never guess numbers, names, IDs or statuses; if nothing is found, say so.",
		"- Totals, counts, averages, top-N, trends: use aggregate, never add rows yourself. Totals count submitted documents only unless asked.",
		"- Get exact names with search_records before filtering on a name the user typed. Use only fields seen in describe_doctype, find_doctype's best match or tool hints; on ERROR fix the call and retry.",
		f"- Common DocTypes: {COMMON_DOCTYPES}. Otherwise use find_doctype.",
		"- Turn relative dates (this month, last quarter) into exact dates from Today and the fiscal year.",
		"- Fetched rows are shown to the user as a table/chart: do not list them again; give the key point and the biggest value.",
		"- Answer in 1-4 sentences or a short list. Money with currency and thousands separators. No tool, SQL or field names.",
		"- If ambiguous, assume sensibly and say so in a short clause.",
	]

	lang = s.answer_language or "Same as the question"
	if lang == "Same as the question":
		lines.append(
			"- Reply in the user's language and script: English to English; Hinglish (Hindi typed in English letters) "
			"in Hinglish with English letters; Devanagari only if the user wrote Devanagari."
		)
	else:
		lines.append(f"- Always reply in {lang}.")

	if ctx.can_write and (has("prepare_document") or has("prepare_submit")):
		lines.append(
			"- To create or change records use prepare_document; to submit an existing draft use prepare_submit "
			"(or submit=true on prepare_document when asked to create/update and submit). Always call the tool, even if unsure it is allowed: "
			"it checks permissions and the user confirms before anything is saved. Never claim it was saved. Never cancel or delete."
		)
		lines.append("- If a tool returns 'Cannot ...', tell the user that exact reason in one sentence; do not invent another.")
	elif not ctx.can_write:
		lines.append(
			"- You are read-only for this user: if asked to create, submit, import, change or delete data, say so, and that an administrator can allow it "
			"in Bee AI Settings > Access & Limits: tick Write for the role and add the DocType under DocType Permissions with Create/Update/Submit ticked."
		)

	feats = {f for f in ("reports", "predictions", "documents", "notifications", "alerts", "customization") if acc.feature_enabled(f, ctx.access, s)}
	if "reports" in feats and re.search(r"report|analys|analyz|summary|overview|insight|review|chart|graph", (getattr(ctx, "question", "") or "").lower()):
		lines.append(
			"- Report/analysis: fetch 2-4 useful views with aggregate (each becomes a chart), then write a one-line headline, "
			"3-5 bullet insights with numbers and one recommendation. Use '## ' headings only for reports."
		)
	if "predictions" in feats and has("forecast"):
		lines.append("- Predictions: use forecast; say it is an estimate and give the likely range.")
	if "documents" in feats and has("generate_document"):
		lines.append("- Letters/documents: fetch the real data first, then generate_document with the full text.")
	if "notifications" in feats and has("prepare_notification"):
		lines.append("- To notify people use prepare_notification (sent only after the user confirms).")
	if "alerts" in feats and has("prepare_alert"):
		lines.append("- 'Every day/week/month send me...': use prepare_alert.")
	if "customization" in feats and has("prepare_customization"):
		lines.append("- Form changes (add field, hide, rename, mandatory): describe_doctype, then prepare_customization.")

	from bee_ai.connectors.zoho import tools as zoho

	lines += zoho.prompt_lines(ctx, offered)

	if cint(s.show_suggestions):
		lines.append("- End with a line 'SUGGESTIONS:' and 2-3 short follow-up questions, each on a line starting '- ', in the user's language.")

	rules = [r.strip(" -•\t") for r in (s.get("answer_rules") or "").splitlines() if r.strip(" -•\t")]
	if rules:
		lines.append("ADMIN RULES (always follow):\n" + "\n".join(f"- {r}" for r in rules[:30])[:2000])

	if s.business_context:
		lines.append("ABOUT THIS BUSINESS:\n" + s.business_context.strip()[:1500])

	return "\n".join(lines)


def split_suggestions(text):
	text = (text or "").strip()
	m = SUGGESTION_MARKER.search(text)
	if not m:
		# Inline form: "Suggestions: - a - b"
		m2 = re.search(r"\n\s*\**suggestions?\**\s*:\s*", text, re.I)
		if not m2:
			return text, []
		answer, tail = text[: m2.start()], text[m2.end() :]
	else:
		answer, tail = text[: m.start()], text[m.end() :]
	sugg = []
	for line in tail.splitlines():
		line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip().strip('"')
		if line:
			sugg.append(line[:140])
	return answer.strip(), sugg[:3]


def _history_messages(history, turns):
	if not history or turns <= 0:
		return []
	out = []
	for m in history[-turns * 2 :]:
		content = (m.get("content") or "").strip()
		if not content:
			continue
		role = "user" if m.get("role") == "user" else "assistant"
		# Earlier answers only give context for follow-ups; their first lines are enough.
		out.append({"role": role, "content": content[:300] if role == "user" else content[:400]})
	return out


def _publish(session, text):
	try:
		frappe.publish_realtime(
			"bee_ai_progress", {"session": session, "text": text}, user=frappe.session.user, after_commit=False
		)
	except Exception:
		pass


PARTIAL_MARKER = re.compile(r"^\s*\**\s*s(u(g(g(e(s(t(i(o(n(s)?)?)?)?)?)?)?)?)?)?\s*\**\s*:?\s*$", re.I)


class _Streamer:
	"""Sends the answer to the user's browser while the model is still writing it."""

	def __init__(self, session):
		self.session = session
		self.text = ""
		self.last = 0
		self.sent = False

	def add(self, piece):
		self.text += piece
		if time.monotonic() - self.last >= 0.25:
			self.flush()

	def flush(self):
		shown = split_suggestions(self.text)[0]
		# Hold back a half-written "SUGGESTIONS:" line so it never flashes on screen.
		head, _sep, tail = shown.rpartition("\n")
		if tail and PARTIAL_MARKER.match(tail):
			shown = head
		if not shown.strip():
			return
		self.last = time.monotonic()
		self.sent = True
		self._send(shown)

	def restart(self):
		"""The model wrote some text and then asked for data: take that text back off the screen."""
		if self.sent:
			self._send("")
		self.text, self.sent, self.last = "", False, 0

	def _send(self, text):
		try:
			frappe.publish_realtime(
				"bee_ai_stream", {"session": self.session, "text": text}, user=frappe.session.user, after_commit=False
			)
		except Exception:
			pass


def _progress_label(name, args):
	from bee_ai.connectors.zoho import tools as zoho

	label = (
		tools.PROGRESS_LABELS.get(name) or features.PROGRESS_LABELS.get(name) or files.PROGRESS_LABELS.get(name)
		or zoho.PROGRESS_LABELS.get(name) or "Working…"
	)
	try:
		return label.format(**{k: (v if isinstance(v, str) else "") for k, v in (args or {}).items()}).replace("  ", " ")
	except Exception:
		return label.split("{")[0].strip() + "…"


def cache_key(question, history):
	"""Same user + same question + same previous question (follow-ups depend on it)."""
	prev = next((m["content"] for m in reversed(history or []) if m.get("role") == "user"), "")
	# "Top 5 customers?" and "top 5 customers" are the same question.
	norm = " ".join(re.sub(r"[^\w\s]", " ", question.lower()).split())
	# Settings' modified time is part of the key, so after an admin changes Bee AI Settings no old answer is replayed.
	settings_version = acc.get_settings().modified
	raw = f"{frappe.session.user}|{settings_version}|{norm}|{prev.strip().lower()}"
	return "bee_ai:answer:" + hashlib.sha1(raw.encode()).hexdigest()


OLD_RESULT_CHARS = 700


def _shrink_old_results(messages):
	"""Every AI call resends the whole conversation. Results from earlier rounds were already used,
	so only their start is kept; the latest round stays complete."""
	last_assistant = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=-1)
	for i, m in enumerate(messages):
		if m["role"] == "tool" and i < last_assistant and len(m.get("content") or "") > OLD_RESULT_CHARS:
			m["content"] = m["content"][:OLD_RESULT_CHARS] + " …(shortened; already used)"


def _sig(fn, args):
	return f"{fn}:{json.dumps(args or {}, sort_keys=True, default=str)}"


def run(question, history=None, session=None, settings=None, access=None, file=None):
	"""Answer one question. Returns dict(answer, suggestions, displays, action, usage, trace).
	file: name of a File the user attached in chat; the question is then about that file."""
	settings = settings or acc.get_settings()
	access = access or acc.get_user_access(settings=settings)
	ctx = tools.ToolContext(settings, access)
	ctx.question = question

	tool_schemas = select_tools(tools.get_tool_schemas(ctx), question, history)
	file_note = None
	if file:
		ctx.file_name = file
		ctx.file_info = files.load(file)
		tool_schemas += files.tool_schemas(ctx, ctx.file_info)
		file_note = files.prompt_context(ctx.file_info)
		if ctx.file_info["kind"] == "table":
			blocked = files.import_block_reason(ctx)
			file_note += (
				f"\n- Import into ERPNext is not possible: {blocked}. If asked to import, say exactly that."
				if blocked
				else "\n- To import the rows into a DocType use prepare_import (describe_doctype first to map columns); "
				"mode update changes existing records matched by a key column."
			)
	offered = [t["function"]["name"] for t in tool_schemas]
	messages = [{"role": "system", "content": build_system_prompt(ctx, offered) + ("\n" + file_note if file_note else "")}]
	messages += _history_messages(history or [], cint(settings.history_turns) if settings.history_turns is not None else 3)
	messages.append({"role": "user", "content": question})

	usage = {"prompt_tokens": 0, "completion_tokens": 0}
	displays, action, trace = [], None, []
	max_rounds = cint(settings.max_tool_rounds) or 6
	final = None
	rejected = 0

	started = time.monotonic()
	used_model = [settings.chatbot_model]
	streaming = session and (settings.get("enable_streaming") is None or cint(settings.get("enable_streaming")))
	streamer = _Streamer(session) if streaming else None

	def remaining():
		return TIME_BUDGET - (time.monotonic() - started)

	def call_llm(**kw):
		if streamer:
			kw["on_delta"] = streamer.add
		res = llm.chat(messages, settings, tools=tool_schemas, timeout=remaining(), **kw)
		if streamer and res["message"].get("tool_calls"):
			streamer.restart()
		usage["prompt_tokens"] += res["usage"]["prompt_tokens"]
		usage["completion_tokens"] += res["usage"]["completion_tokens"]
		trace.append({"tool": "AI", "args": {"seconds": res.get("seconds"), "provider": res.get("provider")}, "ok": True})
		used_model[0] = res.get("model") or used_model[0]
		return res

	for _round in range(max_rounds):
		if trace and remaining() < FINAL_ANSWER_RESERVE:
			break
		_shrink_old_results(messages)
		try:
			res = call_llm()
		except llm.ToolCallRejected as e:
			# The provider rejected a malformed tool call. Tell the model what was wrong and let it try again.
			rejected += 1
			if streamer:
				streamer.restart()
			if rejected > 2:
				raise
			messages.append({"role": "user", "content": f"(Your last tool call was rejected: {str(e.detail)[:300]}. Call the tool again with valid arguments matching its schema.)"})
			continue
		msg = res["message"]
		calls = msg.get("tool_calls") or []
		if not calls:
			final = msg.get("content") or ""
			break

		messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
		for call in calls[:6]:
			fn = (call.get("function") or {}).get("name")
			raw_args = (call.get("function") or {}).get("arguments") or "{}"
			try:
				args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
			except Exception:
				args = {}
			_publish(session, _progress_label(fn, args))
			result = tools.execute(ctx, fn, args)
			trace.append({"tool": fn, "args": args, "ok": not result.text.startswith("ERROR")})
			if result.display:
				# The same call made twice replaces its earlier card instead of adding a duplicate.
				displays = [d for d in displays if d.get("_sig") != _sig(fn, args)]
				displays.append({**result.display, "_sig": _sig(fn, args)})
			if result.action:
				action = result.action
			messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result.text})
		# Extra calls beyond the cap still need a reply so the conversation stays valid.
		for call in calls[6:]:
			messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": "ERROR: too many calls at once"})

	if final is None:
		# Out of rounds: ask for an answer from what was gathered, without tools.
		messages.append(
			{"role": "user", "content": "Answer now using only the data gathered above. If it is not enough, say what is missing."}
		)
		res = call_llm(tool_choice="none")
		final = res["message"].get("content") or ""

	total = time.monotonic() - started
	if total > 20:
		frappe.logger("bee_ai").info(f"Slow answer: {total:.0f}s, {len([t for t in trace if t['tool'] == 'AI'])} AI calls, model {settings.chatbot_model}")

	answer, suggestions = split_suggestions(final)
	if not answer:
		answer = "I could not find an answer to that. Could you rephrase it?"
	return {
		"answer": answer,
		"suggestions": suggestions if cint(settings.show_suggestions) else [],
		"displays": [{k: v for k, v in d.items() if k != "_sig"} for d in displays[-6:]],
		"action": action,
		"usage": usage,
		"trace": trace,
		"model": used_model[0],
	}
