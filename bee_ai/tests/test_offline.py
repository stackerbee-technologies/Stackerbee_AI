# Run with: bench --site <site> run-tests --app bee_ai --module bee_ai.tests.test_offline
# Needs ERPNext with a company (bench --site <site> execute erpnext.setup.utils.before_tests).

import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_months, flt, get_first_day, getdate, nowdate

from bee_ai import api
from bee_ai.engine import access as acc
from bee_ai.engine import llm, offline
from bee_ai.install import sync_offline_intents

CUSTOMERS = ["Sharma Traders", "Sharma Foods", "Gupta Electronics"]
ITEMS = ["Steel Rod", "Copper Wire"]


def _company():
	return frappe.get_all("Company", pluck="name", limit=1)[0]


def _leaf(doctype):
	return frappe.db.get_value(doctype, {"is_group": 0})


def _ensure(doctype, name, values):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)


def _invoice(customer, item, qty, rate, date):
	si = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"customer": customer,
			"company": _company(),
			"posting_date": date,
			"set_posting_time": 1,
			"due_date": date,
			"items": [{"item_code": item, "qty": qty, "rate": rate}],
		}
	)
	si.insert(ignore_permissions=True)
	si.submit()
	return si


def _ask(question, **kw):
	settings = acc.get_settings()
	return offline.answer(question, settings, acc.get_user_access(settings=settings), **kw)


class TestOffline(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		settings.enabled = 1
		settings.set("access_rules", [])
		settings.set("doctype_rules", [])
		settings.data_access_mode = "All DocTypes the user can read"
		settings.answer_language = "Same as the question"
		settings.offline_mode = "When AI is unavailable"
		settings.offline_strictness = "Normal"
		settings.show_suggestions = 1
		settings.save()
		# Start from the shipped ready questions (a plain delete, so they are not remembered as deleted by the admin).
		frappe.db.delete("Bee AI Intent", {"is_standard": 1})
		sync_offline_intents()
		company = _company()
		for c in CUSTOMERS:
			_ensure("Customer", c, {"customer_name": c, "customer_group": _leaf("Customer Group"), "territory": _leaf("Territory")})
		for i in ITEMS:
			_ensure("Item", i, {"item_code": i, "item_name": i, "item_group": _leaf("Item Group"), "stock_uom": "Nos", "is_stock_item": 1})
		_ensure("Supplier", "Verma Supplies", {"supplier_name": "Verma Supplies", "supplier_group": _leaf("Supplier Group")})
		frappe.db.delete("Sales Invoice", {"customer": ["in", CUSTOMERS]})
		today = nowdate()
		this_month = getdate(today).day > 1 and add_days(today, -1) or today
		last_month = add_days(get_first_day(today), -5)
		cls.dates = {"this": this_month, "last": last_month}
		_invoice("Sharma Traders", "Steel Rod", 10, 100, this_month)
		_invoice("Sharma Foods", "Copper Wire", 5, 40, this_month)
		_invoice("Gupta Electronics", "Steel Rod", 3, 100, this_month)
		_invoice("Gupta Electronics", "Copper Wire", 1, 50, last_month)
		warehouse = frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "warehouse_name": "Stores"})
		if not frappe.db.get_value("Bin", {"item_code": "Steel Rod", "warehouse": warehouse}, "actual_qty"):
			se = frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"stock_entry_type": "Material Receipt",
					"company": company,
					"items": [{"item_code": "Steel Rod", "qty": 25, "t_warehouse": warehouse, "basic_rate": 80}],
				}
			)
			se.insert(ignore_permissions=True)
			se.submit()
		frappe.db.commit()
		frappe.cache().delete_keys("bee_ai:offline_names:")

	def _sales_total(self, start, end, customer=None):
		filters = {"docstatus": 1, "posting_date": ["between", [start, end]]}
		if customer:
			filters["customer"] = customer
		return flt(frappe.db.get_value("Sales Invoice", filters, "sum(grand_total)"))

	# ── matching ───────────────────────────────────────────────────────────

	def test_every_example_question_matches_its_own_intent(self):
		for intent in offline.load_intents():
			if intent.requires_name or not intent.example_question:
				continue
			for example in intent.example_question.split("|"):
				res = _ask(example.strip())
				self.assertTrue(res["offline_matched"], f"{intent.title}: '{example.strip()}' -> {res['answer']}")
				self.assertEqual(res["offline_intent"], intent.name, f"'{example.strip()}' matched {res['offline_intent']}")

	def test_sales_this_month_numbers(self):
		start, end = offline.period_range("this_month")
		res = _ask("Is mahine ki total sales kitni hai")
		self.assertEqual(res["offline_intent"], "Total sales")
		expected = self._sales_total(start, end)
		self.assertGreater(expected, 0)
		self.assertIn(offline._fmt(expected, "Currency"), res["answer"])
		self.assertIn("hai", res["answer"])  # Hinglish template
		res_en = _ask("total sales this month")
		self.assertTrue(res_en["answer"].startswith("Total sales this month"))

	def test_customer_name_filter(self):
		start, end = offline.period_range("this_month")
		res = _ask("Gupta Electronics ki is mahine ki sales")
		self.assertEqual(res["offline_intent"], "Total sales")
		self.assertIn(offline._fmt(self._sales_total(start, end, "Gupta Electronics"), "Currency"), res["answer"])
		self.assertIn("Gupta Electronics", res["answer"])
		# A short, slightly misspelt name still matches.
		res = _ask("sales of gupta electronic this month")
		self.assertIn("Gupta Electronics", res["answer"])

	def test_ambiguous_name_asks_which(self):
		res = _ask("sharma ki sales")
		self.assertFalse(res["offline_matched"])
		self.assertEqual(len(res["suggestions"]), 2)
		self.assertTrue(any("Sharma Traders" in s for s in res["suggestions"]))

	def test_unknown_name_is_not_ignored(self):
		res = _ask("sales of qwertyzz enterprises this month")
		self.assertFalse(res["offline_matched"])
		self.assertIn("qwertyzz", res["answer"])

	def test_needs_ai(self):
		res = _ask("why did sales drop last month")
		self.assertFalse(res["offline_matched"])
		self.assertIn("AI", res["answer"])
		self.assertTrue(res["suggestions"])

	def test_gibberish_gets_suggestions(self):
		res = _ask("what is the weather like")
		self.assertFalse(res["offline_matched"])
		self.assertTrue(res["suggestions"])

	def test_item_sales_uses_item_amount(self):
		start, end = offline.period_range("this_fy")
		res = _ask("Steel Rod ki sales")
		self.assertEqual(res["offline_intent"], "Sales of one item")
		amount = flt(
			frappe.db.sql(
				"""select sum(i.amount) from `tabSales Invoice Item` i join `tabSales Invoice` s on s.name = i.parent
				where s.docstatus = 1 and i.item_code = 'Steel Rod' and s.posting_date between %s and %s""",
				(start, end),
			)[0][0]
		)
		self.assertIn(offline._fmt(amount, "Currency"), res["answer"])

	def test_top_customers_with_limit(self):
		res = _ask("top 2 customers this month")
		self.assertEqual(res["offline_intent"], "Top customers by sales")
		self.assertEqual(len(res["displays"][0]["rows"]), 2)
		self.assertIn("Sharma Traders", res["answer"])  # 1,000 is the biggest this month

	def test_trend_and_records(self):
		res = _ask("sales trend by month")
		self.assertEqual(res["offline_intent"], "Sales trend by month")
		self.assertTrue(res["displays"][0]["chart"])
		res = _ask("latest invoices of gupta electronics")
		self.assertEqual(res["offline_intent"], "Latest sales invoices")
		self.assertTrue(all(r["customer"] == "Gupta Electronics" for r in res["displays"][0]["rows"]))

	def test_stock(self):
		res = _ask("Steel Rod ka stock kitna hai")
		self.assertEqual(res["offline_intent"], "Stock quantity")
		self.assertIn("25", res["answer"])

	def test_default_period_is_said(self):
		res = _ask("total sales")
		self.assertIn("this fiscal year", res["answer"])

	def test_dates(self):
		today = getdate("2026-10-27")
		cases = {
			"aaj": ("2026-10-27", "2026-10-27"),
			"kal": ("2026-10-26", "2026-10-26"),
			"pichle mahine": ("2026-09-01", "2026-09-30"),
			"last month": ("2026-09-01", "2026-09-30"),
			"is hafte": ("2026-10-26", "2026-10-27"),
			"last 7 days": ("2026-10-21", "2026-10-27"),
			"pichle 3 mahine": ("2026-07-28", "2026-10-27"),
			"march 2025": ("2025-03-01", "2025-03-31"),
			"in 2025": ("2025-01-01", "2025-12-31"),
			"is quarter": ("2026-10-01", "2026-10-27"),
			"last quarter": ("2026-07-01", "2026-09-30"),
			"इस महीने": ("2026-10-01", "2026-10-27"),
		}
		for text, (start, end) in cases.items():
			period, rest = offline.parse_period(offline.canon(text), today)
			self.assertIsNotNone(period, text)
			self.assertEqual((str(period["from"]), str(period["to"])), (start, end), text)
			self.assertEqual(rest.strip(), "", text)
		period, _rest = offline.parse_period(offline.canon("december"), today)
		self.assertEqual(str(period["from"]), "2025-12-01")  # a month still ahead means last year

	def test_strict_mode(self):
		settings = acc.get_settings()
		settings.offline_strictness = "Strict"
		res = offline.answer("how many customers do we have amazing", settings, acc.get_user_access(settings=settings))
		self.assertFalse(res["offline_matched"])
		settings.offline_strictness = "Normal"
		res = offline.answer("how many customers do we have amazing", settings, acc.get_user_access(settings=settings))
		self.assertTrue(res["offline_matched"])
		self.assertIn("amazing", res["answer"])
		# Where names are looked up, an unknown word is reported instead of being ignored.
		res = offline.answer("total sales this month amazing", settings, acc.get_user_access(settings=settings))
		self.assertFalse(res["offline_matched"])

	def test_permissions_apply(self):
		email = "bee.offline.test@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": "Offline", "send_welcome_email": 0}).insert(ignore_permissions=True)
		frappe.set_user(email)
		try:
			res = _ask("total sales this month")
			self.assertNotIn(offline._fmt(self._sales_total(*offline.period_range("this_month")), "Currency"), res["answer"])
		finally:
			frappe.set_user("Administrator")

	# ── the answer pipeline ────────────────────────────────────────────────

	def _set(self, **values):
		settings = frappe.get_doc("Bee AI Settings")
		settings.update(values)
		settings.save()

	def test_ai_down_falls_back_to_offline(self):
		self._set(offline_mode="When AI is unavailable", cache_minutes=0)
		with patch("bee_ai.engine.agent.run", side_effect=llm.LLMError("quota over", True, 60)):
			res = api.answer_question("total sales this month")
		self.assertNotIn("error", res)
		self.assertTrue(res["offline"])
		self.assertTrue(res["answer"].startswith("Total sales this month"))
		status = frappe.get_all("Bee AI Audit Log", filters={"question": "total sales this month"}, pluck="status", order_by="creation desc", limit=1)
		self.assertEqual(status, ["Offline Answer"])

	def test_offline_off_shows_error(self):
		self._set(offline_mode="Off", cache_minutes=0)
		try:
			with patch("bee_ai.engine.agent.run", side_effect=llm.LLMError("quota over", True, 60)):
				res = api.answer_question("total sales this month")
			self.assertEqual(res["error"], "quota over")
		finally:
			self._set(offline_mode="When AI is unavailable")

	def test_always_offline_never_calls_ai(self):
		self._set(offline_mode="Always (never use AI)", cache_minutes=0)
		try:
			with patch("bee_ai.engine.agent.run") as run:
				res = api.answer_question("top customers this month")
			run.assert_not_called()
			self.assertTrue(res["offline"])
		finally:
			self._set(offline_mode="When AI is unavailable")


def _response(status, body):
	res = MagicMock()
	res.status_code = status
	res.json.return_value = body
	res.text = json.dumps(body)
	return res


OK = {"choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}], "usage": {}}


class TestProviders(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		self.saved = {f: settings.get(f) for f in ("chatbot_endpoint", "chatbot_model", "fallback_model")}
		settings.chatbot_endpoint = "https://main.example.com/v1/chat/completions"
		settings.chatbot_model = "main-model"
		settings.fallback_model = ""
		settings.chatbot_api_key = "main-key"
		settings.enable_provider_failover = 1
		settings.provider_cooldown_minutes = 30
		settings.set("ai_providers", [])
		settings.append("ai_providers", {"enabled": 1, "provider_name": "Groq", "endpoint": "https://groq.example.com/v1/chat/completions", "model": "backup-model", "api_key": "groq-key"})
		settings.append("ai_providers", {"enabled": 1, "provider_name": "Ollama", "endpoint": "http://localhost:11434/v1/chat/completions", "model": "qwen2.5"})
		settings.save()
		self.settings = frappe.get_doc("Bee AI Settings")
		llm.clear_down_providers()

	def tearDown(self):
		settings = frappe.get_doc("Bee AI Settings")
		settings.update(self.saved)
		settings.set("ai_providers", [])
		settings.save()
		llm.clear_down_providers()

	def test_providers_and_keys(self):
		providers = llm.get_providers(self.settings)
		self.assertEqual([p.label for p in providers], ["Main", "Groq", "Ollama"])
		self.assertEqual(providers[1].api_key, "groq-key")
		self.assertEqual(providers[2].api_key, "local")  # local servers need no key
		self.assertEqual(providers[1].chatbot_model, "backup-model")
		self.assertEqual(providers[1].get("max_tokens"), self.settings.max_tokens)

	def _post_by_host(self, answers, seen):
		def fake_post(settings, headers, payload, limit, model, n):
			seen.append((settings.label, headers["Authorization"]))
			return answers[settings.label]

		return fake_post

	def test_quota_switches_and_skips(self):
		seen = []
		quota = _response(429, {"error": {"message": "You exceeded your current quota"}})
		answers = {"Main": quota, "Groq": _response(200, OK)}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)), patch("bee_ai.engine.llm.RETRY_WAITS", (0, 0)):
			res = llm.chat([{"role": "user", "content": "hi"}], self.settings)
			self.assertEqual(res["provider"], "Groq")
			self.assertIn(("Groq", "Bearer groq-key"), seen)
			seen.clear()
			res = llm.chat([{"role": "user", "content": "hi"}], self.settings)
		self.assertEqual(res["provider"], "Groq")
		self.assertNotIn("Main", [s[0] for s in seen])  # the out-of-quota main AI is skipped for a while

	def test_rejected_key_switches(self):
		seen = []
		answers = {"Main": _response(401, {"error": {"message": "bad key"}}), "Groq": _response(503, {}), "Ollama": _response(200, OK)}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)), patch("bee_ai.engine.llm.RETRY_WAITS", (0, 0)):
			res = llm.chat([{"role": "user", "content": "hi"}], self.settings)
		self.assertEqual(res["provider"], "Ollama")

	def test_all_down_raises(self):
		seen = []
		bad = _response(401, {"error": {"message": "bad key"}})
		answers = {"Main": bad, "Groq": bad, "Ollama": bad}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)):
			with self.assertRaises(llm.LLMError):
				llm.chat([{"role": "user", "content": "hi"}], self.settings)
			seen.clear()
			with self.assertRaises(llm.LLMError) as e:
				llm.chat([{"role": "user", "content": "hi"}], self.settings)
		self.assertEqual(seen, [])  # nothing is tried while all are cooling down
		self.assertIn("unavailable", str(e.exception))
		# Saving the settings tries every AI again.
		self.settings.save()
		self.assertEqual(len([p for p in llm.get_providers(self.settings) if not frappe.cache().get_value(llm._down_key(p), expires=True)]), 3)

	def test_failover_off_uses_main_only(self):
		self.settings.enable_provider_failover = 0
		seen = []
		answers = {"Main": _response(401, {"error": {"message": "bad key"}}), "Groq": _response(200, OK)}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)):
			with self.assertRaises(llm.LLMError):
				llm.chat([{"role": "user", "content": "hi"}], self.settings)
		self.assertEqual([s[0] for s in seen], ["Main"])

	def test_tool_call_rejected_does_not_switch(self):
		seen = []
		answers = {"Main": _response(400, {"error": {"message": "tool_use_failed"}}), "Groq": _response(200, OK)}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)):
			with self.assertRaises(llm.ToolCallRejected):
				llm.chat([{"role": "user", "content": "hi"}], self.settings)
		self.assertEqual([s[0] for s in seen], ["Main"])

	def test_rate_limit_is_short_cooldown(self):
		seen = []
		answers = {"Main": _response(429, {"error": {"message": "Rate limit reached: tokens per minute"}}), "Groq": _response(200, OK)}
		with patch("bee_ai.engine.llm._post", side_effect=self._post_by_host(answers, seen)), patch("bee_ai.engine.llm.RETRY_WAITS", (0, 0)):
			llm.chat([{"role": "user", "content": "hi"}], self.settings)
		main = llm.get_providers(self.settings)[0]
		ttl = frappe.cache().ttl(frappe.cache().make_key(llm._down_key(main)))
		self.assertTrue(0 < ttl <= llm.SHORT_COOLDOWN)
