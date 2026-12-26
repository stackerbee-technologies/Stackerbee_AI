# Run with: bench --site <site> run-tests --app bee_ai

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from bee_ai.engine import access as acc
from bee_ai.engine import agent, tools


def _ctx():
	settings = acc.get_settings()
	return tools.ToolContext(settings, acc.get_user_access(settings=settings))


class TestBeeAIEngine(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		settings.enabled = 1
		settings.set("access_rules", [])
		settings.set("doctype_rules", [])
		settings.data_access_mode = "All DocTypes the user can read"
		settings.save()
		for i, status in enumerate(["Open", "Open", "Closed"]):
			frappe.get_doc({"doctype": "ToDo", "description": f"bee test {i}", "status": status}).insert()

	def test_split_suggestions(self):
		answer, sugg = agent.split_suggestions("Sales are up.\n\nSUGGESTIONS:\n- Show by month\n- Top items")
		self.assertEqual(answer, "Sales are up.")
		self.assertEqual(sugg, ["Show by month", "Top items"])
		self.assertEqual(agent.split_suggestions("Just text")[1], [])

	def test_aggregate_group_by(self):
		res = tools.execute(
			_ctx(), "aggregate",
			{"doctype": "ToDo", "metrics": [{"fn": "count"}], "group_by": ["status"], "filters": [["description", "like", "bee test%"]]},
		)
		rows = {r["status"]: r["count"] for r in json.loads(res.text)["rows"]}
		self.assertEqual(rows.get("Open"), 2)
		self.assertEqual(rows.get("Closed"), 1)
		self.assertTrue(res.display and res.display["chart"])

	def test_unknown_field_gives_hint(self):
		res = tools.execute(_ctx(), "list_records", {"doctype": "ToDo", "fields": ["statuss"]})
		self.assertTrue(res.text.startswith("ERROR"))
		self.assertIn("status", res.text)

	def test_blocked_doctype(self):
		res = tools.execute(_ctx(), "list_records", {"doctype": "User"})
		self.assertIn("not enabled", res.text)

	def test_agent_runs_tool_then_answers(self):
		calls = []

		def fake_chat(messages, settings, tools=None, max_tokens=None, tool_choice="auto", timeout=None):
			calls.append(messages)
			if not any(m["role"] == "tool" for m in messages):
				return {
					"message": {
						"content": None,
						"tool_calls": [{
							"id": "c1",
							"type": "function",
							"function": {"name": "aggregate", "arguments": json.dumps({"doctype": "ToDo", "metrics": [{"fn": "count"}], "filters": [["description", "like", "bee test%"]]})},
						}],
					},
					"usage": {"prompt_tokens": 10, "completion_tokens": 5},
				}
			count = json.loads(messages[-1]["content"])["rows"][0]["count"]
			return {"message": {"content": f"You have {count} test tasks.\nSUGGESTIONS:\n- Show open ones"}, "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

		with patch("bee_ai.engine.llm.chat", side_effect=fake_chat):
			result = agent.run("how many test tasks?")
		self.assertEqual(result["answer"], "You have 3 test tasks.")
		self.assertEqual(result["suggestions"], ["Show open ones"])
		self.assertEqual(result["usage"]["prompt_tokens"], 20)
		self.assertEqual(len(calls), 2)
		self.assertEqual(len([t for t in result["trace"] if t["tool"] == "AI"]), 2)

	def test_time_budget_forces_final_answer(self):
		seen = []

		def fake_chat(messages, settings, tools=None, max_tokens=None, tool_choice="auto", timeout=None):
			seen.append(tool_choice)
			if tool_choice == "none":
				return {"message": {"content": "Partial answer."}, "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
			call = {"id": "c1", "type": "function", "function": {"name": "find_doctype", "arguments": '{"query": "invoice"}'}}
			return {"message": {"content": None, "tool_calls": [call]}, "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

		with patch("bee_ai.engine.llm.chat", side_effect=fake_chat), patch("bee_ai.engine.agent.TIME_BUDGET", 0):
			result = agent.run("loop please")
		self.assertEqual(seen, ["auto", "none"])
		self.assertEqual(result["answer"], "Partial answer.")

	def test_access_rules_combine(self):
		settings = frappe.get_doc("Bee AI Settings")
		settings.set("access_rules", [
			{"role": "System Manager", "daily_limit": 5, "allow_write": 0, "allow_voice": 0},
			{"role": "Administrator", "daily_limit": 0, "allow_write": 1, "allow_voice": 1},
		])
		access = acc.get_user_access("Administrator", settings=settings)
		self.assertTrue(access["allowed"])
		self.assertEqual(access["daily_limit"], 0)
		self.assertTrue(access["can_write"])

	def test_writes_need_doctype_rule(self):
		settings = frappe.get_doc("Bee AI Settings")
		access = {"allowed": True, "can_write": True}
		self.assertFalse(acc.can_write_doctype("ToDo", "create", access, settings))
		settings.append("doctype_rules", {"document_type": "ToDo", "allow_read": 1, "allow_create": 1})
		self.assertTrue(acc.can_write_doctype("ToDo", "create", access, settings))
		self.assertFalse(acc.can_write_doctype("ToDo", "write", access, settings))


def _months_back(n):
	"""Labels for the n completed months before the current one, oldest first."""
	from frappe.utils import add_months, getdate, nowdate

	start = getdate(nowdate()).replace(day=1)
	return [add_months(start, -i).strftime("%Y-%m") for i in range(n, 0, -1)]


def _series_result(pairs):
	return tools.ToolResult(
		"{}",
		display={
			"type": "table",
			"columns": [{"key": "period", "label": "Period", "fieldtype": "Data"}, {"key": "sum_x", "label": "Total X", "fieldtype": "Currency"}],
			"rows": [{"period": p, "sum_x": v} for p, v in pairs],
			"chart": {"label_keys": ["period"], "value_keys": ["sum_x"]},
		},
	)


class TestBeeAIFeatures(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		settings.enabled = 1
		settings.set("access_rules", [])
		settings.enable_predictions = settings.enable_customization = settings.enable_reports = 1
		settings.enable_notifications = 0
		settings.save()

	def test_forecast_follows_trend(self):
		from bee_ai.engine import features

		labels = _months_back(8)
		pairs = [(p, 100 + 10 * i) for i, p in enumerate(labels)]
		with patch("bee_ai.engine.features.aggregate", return_value=_series_result(pairs)):
			res = features.forecast(_ctx(), "ToDo", metric={"fn": "sum", "field": "x"}, periods=2)
		out = json.loads(res.text)
		self.assertAlmostEqual(out["forecast"][0]["value"], 180, delta=0.5)
		self.assertAlmostEqual(out["forecast"][1]["value"], 190, delta=0.5)
		self.assertEqual(res.display["chart"]["forecast_from"], 8)

	def test_forecast_fills_missing_months(self):
		from bee_ai.engine import features

		labels = _months_back(6)
		pairs = [(p, 50) for i, p in enumerate(labels) if i != 2]  # one month with no sales
		with patch("bee_ai.engine.features.aggregate", return_value=_series_result(pairs)):
			res = features.forecast(_ctx(), "ToDo", metric={"fn": "sum", "field": "x"}, periods=1)
		actual = [r for r in res.display["rows"] if r["type"] == "Actual"]
		self.assertEqual(len(actual), 6)
		self.assertEqual(actual[2]["value"], 0)

	def test_switched_off_feature_is_hidden(self):
		names = [t["function"]["name"] for t in tools.get_tool_schemas(_ctx())]
		self.assertIn("forecast", names)
		self.assertNotIn("prepare_notification", names)
		res = tools.execute(_ctx(), "prepare_notification", {"subject": "a", "message": "b", "users": ["Administrator"]})
		self.assertTrue(res.text.startswith("ERROR"))

	def test_customization_rename_label(self):
		res = tools.execute(_ctx(), "prepare_customization", {"doctype": "Customer", "change": "rename", "fieldname": "customer_group", "label": "Bee Test Label"})
		self.assertEqual(res.action["kind"], "customization")
		tools.execute_action(res.action["id"])
		try:
			self.assertEqual(frappe.get_meta("Customer").get_field("customer_group").label, "Bee Test Label")
		finally:
			frappe.db.delete("Property Setter", {"doc_type": "Customer", "field_name": "customer_group", "property": "label", "value": "Bee Test Label"})
			frappe.clear_cache(doctype="Customer")

	def test_alert_due(self):
		from datetime import datetime

		from bee_ai.alerts import is_due

		a = frappe._dict(frequency="Weekly", weekday="Monday", send_at_hour=9, last_run_on=None)
		self.assertTrue(is_due(a, datetime(2026, 10, 12, 9, 5)))  # a Monday
		self.assertFalse(is_due(a, datetime(2026, 10, 12, 8, 5)))
		self.assertFalse(is_due(a, datetime(2026, 10, 13, 9, 5)))
		a.last_run_on = "2026-10-12 09:00:00"
		self.assertFalse(is_due(a, datetime(2026, 10, 12, 10, 5)))

	def test_report_html_has_chart(self):
		from bee_ai.reports import build_html

		d = _series_result([("2026-01", 10), ("2026-02", 20), ("2026-03", 15)]).display
		html = build_html("Test", "## Summary\n- Up", [d])
		self.assertIn("<svg", html)
		self.assertIn("Total X", html)


class _Res:
	def __init__(self, code, body):
		self.status_code = code
		self._body = body
		self.text = json.dumps(body)

	def json(self):
		return self._body


class TestBeeAILLM(FrappeTestCase):

	def test_busy_model_retries_then_uses_fallback(self):
		from bee_ai.engine import llm

		busy = _Res(503, [{"error": {"code": 503, "message": "This model is currently experiencing high demand."}}])
		ok = _Res(200, {"choices": [{"message": {"content": "OK"}}], "usage": {}})
		calls = []

		def fake_post(settings, headers, payload, limit, model, n):
			calls.append(model)
			return ok if model == "backup-model" else busy

		settings = frappe.get_doc("Bee AI Settings")
		settings.chatbot_model, settings.fallback_model = "main-model", "backup-model"
		frappe.cache().delete_value(llm._busy_key(settings, "main-model"))
		with patch("bee_ai.engine.llm._post", side_effect=fake_post), patch("bee_ai.engine.llm.get_api_key", return_value="k"), patch("bee_ai.engine.llm.RETRY_WAITS", (0, 0)):
			res = llm.chat([{"role": "user", "content": "hi"}], settings)
		self.assertEqual(calls, ["main-model", "main-model", "main-model", "backup-model"])
		self.assertEqual(res["model"], "backup-model")

	def test_busy_model_gives_friendly_error(self):
		from bee_ai.engine import llm

		busy = _Res(503, [{"error": {"code": 503, "message": "high demand"}}])
		settings = frappe.get_doc("Bee AI Settings")
		settings.chatbot_model, settings.fallback_model = "main-model", None
		with patch("bee_ai.engine.llm._post", return_value=busy), patch("bee_ai.engine.llm.get_api_key", return_value="k"), patch("bee_ai.engine.llm.RETRY_WAITS", (0, 0)):
			with self.assertRaises(llm.LLMError) as e:
				llm.chat([{"role": "user", "content": "hi"}], settings)
		self.assertIn("overloaded", str(e.exception))
		self.assertNotIn("{", str(e.exception))

	def test_streamed_answer_and_tool_calls_are_rebuilt(self):
		from bee_ai.engine import llm

		class _Stream:
			def __init__(self, chunks):
				self.lines = [f"data: {json.dumps(c)}" for c in chunks] + ["data: [DONE]"]

			def iter_lines(self, decode_unicode=False):
				return iter(self.lines)

			def close(self):
				pass

		pieces = []
		message, usage = llm._read_stream(
			_Stream(
				[
					{"choices": [{"delta": {"content": "Hel"}}]},
					{"choices": [{"delta": {"content": "lo"}}]},
					{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "aggregate", "arguments": '{"doc'}, "extra_content": {"sig": 1}}]}}]},
					{"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'type": "ToDo"}'}}]}}]},
					{"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
				]
			),
			pieces.append,
		)
		self.assertEqual(pieces, ["Hel", "lo"])
		self.assertEqual(message["content"], "Hello")
		call = message["tool_calls"][0]
		self.assertEqual(json.loads(call["function"]["arguments"]), {"doctype": "ToDo"})
		self.assertEqual(call["extra_content"], {"sig": 1})
		self.assertEqual(usage["prompt_tokens"], 7)

	def test_file_query_on_attached_sheet(self):
		from bee_ai.engine import files

		csv = "Customer,Amount,City\nZed,1200.5,Pune\nAlpha,\"3,400\",Delhi\nZed,800,Pune\n"
		f = frappe.get_doc({"doctype": "File", "file_name": "bee_test.csv", "content": csv, "is_private": 1}).insert()
		ctx = _ctx()
		ctx.file_name, ctx.file_info = f.name, files.load(f.name)
		self.assertEqual(ctx.file_info["types"][:2], ["text", "number"])
		res = files.file_query(ctx, metrics=[{"fn": "sum", "column": "amount"}], group_by=["Customer"])
		rows = json.loads(res.text)["rows"]
		self.assertEqual(rows[0], {"Customer": "Alpha", "Sum of Amount": 3400})
		self.assertEqual(rows[1]["Sum of Amount"], 2000.5)
		self.assertTrue(res.display["chart"])
		res = files.file_query(ctx, filters=[["City", "=", "Pune"]], columns=["Customer", "Amount"])
		self.assertEqual(json.loads(res.text)["total_matching"], 2)
		self.assertIn("No column", tools.execute(ctx, "file_query", {"group_by": ["Region"]}).text)

	def test_whatsapp_helpers(self):
		from bee_ai import whatsapp

		settings = frappe._dict(whatsapp_default_country_code="91")
		self.assertEqual(whatsapp.normalize("098765 43210", settings), "919876543210")
		self.assertEqual(whatsapp.normalize("+44 20 7946 0958", settings), "442079460958")
		self.assertIsNone(whatsapp.normalize("12345", settings))
		self.assertEqual(whatsapp.to_whatsapp_text("## Sales\nTotal **₹5,000**"), "*Sales*\nTotal *₹5,000*")

	def test_alert_goes_to_whatsapp_and_owner_by_default(self):
		from bee_ai import alerts

		frappe.db.set_value("User", "Administrator", "mobile_no", "9876543210")
		alert = frappe.get_doc({"doctype": "Bee AI Alert", "title": "Daily tasks", "question": "open tasks", "channel": "Email and WhatsApp", "attach_pdf": 0}).insert()
		fake = {"answer": "**3** open tasks", "displays": [], "usage": {}, "trace": []}
		with patch("bee_ai.engine.agent.run", return_value=fake), patch("bee_ai.whatsapp.send_report", return_value=(1, [])) as wa, patch("frappe.sendmail") as mail:
			alerts.run_alert(alert.name)
		self.assertEqual(wa.call_args[0][1], ["919876543210"])
		self.assertTrue(mail.called)

	def test_bot_links_telegram_and_confirms_with_yes(self):
		from bee_ai import bots

		frappe.db.set_single_value("Bee AI Settings", {"enable_telegram": 1, "telegram_bot_username": "bee_test_bot"})
		code = bots.get_telegram_link()["url"].split("start=")[1]
		sent = []
		answer = {"session": None, "answer": "Prepared.", "displays": [], "action": {"id": "a1", "label": "Create ToDo", "values": {"description": "x"}}}
		with patch("bee_ai.bots._send", side_effect=lambda ch, ext, text, st: sent.append(text)), patch(
			"bee_ai.api.answer_question", return_value=answer
		), patch("bee_ai.api.confirm_action", return_value={"message": "Saved", "name": "T1"}) as confirm:
			bots.handle_message("Telegram", "4242", "/start " + code)
			bots.handle_message("Telegram", "4242", "make a todo")
			bots.handle_message("Telegram", "4242", "haan")
			bots.handle_message("Telegram", "777", "hi")
		self.assertIn("Connected", sent[0])
		self.assertIn("Reply YES", sent[1])
		confirm.assert_called_once_with("a1")
		self.assertIn("Done", sent[2])
		self.assertIn("chat ID is 777", sent[3])
		self.assertEqual(frappe.session.user, "Administrator")

	def test_rejected_tool_call_is_retried(self):
		from bee_ai.engine import llm

		calls = []

		def fake_chat(messages, settings, **kw):
			calls.append(messages[-1]["content"])
			if len(calls) == 1:
				raise llm.ToolCallRejected("tool call validation failed")
			return {"message": {"content": "Done."}, "usage": {"prompt_tokens": 1, "completion_tokens": 1}, "seconds": 0, "model": "m"}

		with patch("bee_ai.engine.llm.chat", side_effect=fake_chat):
			result = agent.run("how many test tasks?")
		self.assertEqual(result["answer"], "Done.")
		self.assertIn("rejected", calls[1])

	def test_extra_tools_only_when_asked(self):
		names = lambda q: {t["function"]["name"] for t in agent.select_tools(tools.get_tool_schemas(_ctx()), q)}
		self.assertNotIn("prepare_notification", names("show sales order count by status"))
		self.assertNotIn("forecast", names("show sales order count by status"))
		self.assertIn("aggregate", names("show sales order count by status"))
