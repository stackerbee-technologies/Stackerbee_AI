# Run with: bench --site <site> run-tests --app bee_ai --module bee_ai.tests.test_zoho
# Zoho is faked: no Zoho account or network is needed.

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from bee_ai.connectors.zoho import auth, client
from bee_ai.connectors.zoho import tools as zoho
from bee_ai.engine import access as acc
from bee_ai.engine import agent, tools

INVOICES = [
	{"invoice_id": "1001", "invoice_number": "INV-001", "date": "2026-09-05", "customer_name": "Rahul Traders", "status": "paid", "total": 1000, "balance": 0},
	{"invoice_id": "1002", "invoice_number": "INV-002", "date": "2026-10-02", "customer_name": "Rahul Traders", "status": "unpaid", "total": 2500.5, "balance": 2500.5},
	{"invoice_id": "1003", "invoice_number": "INV-003", "date": "2026-10-20", "customer_name": "Sharma & Sons", "status": "overdue", "total": 400, "balance": 400},
]


class _Res:
	def __init__(self, status, data):
		self.status_code = status
		self._data = data

	def json(self):
		return self._data


class FakeZoho:
	"""Answers like Zoho's APIs; records every call."""

	def __init__(self):
		self.calls = []
		self.expired_once = False

	def request(self, method, url, params=None, json=None, timeout=None, headers=None):
		self.calls.append((method, url, dict(params or {}), json))
		if self.expired_once:
			self.expired_once = False
			return _Res(401, {"code": "INVALID_TOKEN"})
		if "/books/v3/invoices/1002" in url:
			return _Res(200, {"code": 0, "invoice": dict(INVOICES[1], line_items=[{"name": "Widget", "quantity": 5, "rate": 500.1, "item_total": 2500.5}])})
		if "/books/v3/invoices" in url:
			page = int(params.get("page") or 1)
			per = int(params.get("per_page") or 200)
			rows = INVOICES[(page - 1) * per : page * per]
			return _Res(200, {"code": 0, "invoices": rows, "page_context": {"has_more_page": page * per < len(INVOICES)}})
		if "/books/v3/bills" in url:
			return _Res(200, {"code": 1, "message": "You are not authorized to perform this operation"})
		if url.endswith("/crm/v7/coql"):
			q = json["select_query"]
			if "SUM(Amount)" in q:
				return _Res(200, {"data": [{"Stage": "Qualification", "SUM(Amount)": 5000}, {"Stage": "Closed Won", "SUM(Amount)": 12000}], "info": {"more_records": False}})
			return _Res(400, {"code": "INVALID_QUERY", "message": "invalid query", "status": "error"})
		if "/crm/v7/Deals" in url:
			return _Res(200, {"data": [
				{"id": "9", "Deal_Name": "Big order", "Stage": "Closed Won", "Amount": 12000, "Owner": {"name": "Asha", "id": "1"}, "Created_Time": "2026-10-05T10:00:00+05:30"},
				{"id": "8", "Deal_Name": "Pilot", "Stage": "Qualification", "Amount": 5000, "Owner": {"name": "Ravi", "id": "2"}, "Created_Time": "2026-09-01T10:00:00+05:30"},
			], "info": {"more_records": False}})
		return _Res(404, {"code": 5, "message": "Invalid URL"})


def _ctx():
	settings = acc.get_settings()
	return tools.ToolContext(settings, acc.get_user_access(settings=settings))


class TestBeeAIZoho(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		s = frappe.get_doc("Bee AI Settings")
		s.enabled = 1
		s.set("access_rules", [])
		s.set("zoho_rules", [])
		s.enable_zoho = 1
		s.zoho_data_center = "India (zoho.in)"
		s.zoho_client_id = "1000.TEST"
		s.zoho_client_secret = "secret"
		s.enable_zoho_books = 1
		s.enable_zoho_crm = 1
		s.enable_zoho_inventory = 0
		s.zoho_module_mode = "All modules of the ticked products"
		s.zoho_max_records = 2000
		s.save()
		frappe.db.set_single_value("Bee AI Settings", {"zoho_api_domain": "https://www.zohoapis.in", "zoho_books_org": "60001", "zoho_connected_as": "test"})
		s = frappe.get_doc("Bee AI Settings")
		s.zoho_refresh_token = "refresh-1"
		s.save()
		frappe.clear_document_cache("Bee AI Settings", "Bee AI Settings")

	def setUp(self):
		frappe.cache().set_value(auth.TOKEN_CACHE_KEY, "token-1", expires_in_sec=600)
		frappe.cache().delete_keys("bee_ai:zoho_resp:")
		self.fake = FakeZoho()
		self.p = patch.object(client._session, "request", side_effect=self.fake.request)
		self.p.start()

	def tearDown(self):
		self.p.stop()

	def test_tools_offered_only_when_enabled(self):
		names = [t["function"]["name"] for t in tools.get_tool_schemas(_ctx())]
		self.assertIn("zoho_aggregate", names)
		with patch.object(auth, "enabled_products", return_value=[]):
			names = [t["function"]["name"] for t in tools.get_tool_schemas(_ctx())]
		self.assertNotIn("zoho_list", names)

	def test_list_invoices_with_filter_and_org(self):
		res = tools.execute(_ctx(), "zoho_list", {"product": "books", "module": "invoices", "filters": [["balance", ">", 0]], "order_by": "total desc"})
		data = json.loads(res.text)
		self.assertEqual([r["invoice_number"] for r in data["rows"]], ["INV-002", "INV-003"])
		self.assertEqual(data["rows"][0]["invoice_id"], "1002")
		self.assertEqual(self.fake.calls[0][2]["organization_id"], "60001")
		self.assertTrue(self.fake.calls[0][1].startswith("https://www.zohoapis.in/books/v3/invoices"))
		self.assertEqual(res.display["type"], "table")

	def test_aggregate_by_month_and_paging(self):
		frappe.db.set_single_value("Bee AI Settings", "zoho_max_records", 2000)
		with patch.object(client, "PAGE_SIZE", 2):
			res = tools.execute(
				_ctx(), "zoho_aggregate",
				{"product": "books", "module": "invoices", "metrics": [{"fn": "sum", "field": "total"}, {"fn": "count"}], "period": {"field": "date", "unit": "month"}},
			)
		rows = json.loads(res.text)["rows"]
		self.assertEqual(rows, [{"period": "Sep 2026", "sum_total": 1000, "count": 1}, {"period": "Oct 2026", "sum_total": 2900.5, "count": 2}])
		self.assertEqual(len([c for c in self.fake.calls if "invoices" in c[1]]), 2)
		self.assertTrue(res.display["chart"])

	def test_date_filter_on_datetime_and_lookup_field(self):
		res = tools.execute(_ctx(), "zoho_list", {"product": "crm", "module": "deals", "filters": [["Created_Time", "<=", "2026-10-05"], ["Owner", "=", "Asha"]]})
		rows = json.loads(res.text)["rows"]
		self.assertEqual([r["Deal_Name"] for r in rows], ["Big order"])

	def test_crm_totals_from_coql(self):
		res = tools.execute(_ctx(), "zoho_aggregate", {"product": "crm", "module": "Deals", "metrics": [{"fn": "sum", "field": "Amount"}], "group_by": ["Stage"]})
		rows = json.loads(res.text)["rows"]
		self.assertEqual(rows[0], {"Stage": "Closed Won", "sum_Amount": 12000})
		q = self.fake.calls[0][3]["select_query"]
		self.assertIn("from Deals where id is not null group by Stage", q)

	def test_crm_falls_back_when_coql_fails(self):
		res = tools.execute(_ctx(), "zoho_aggregate", {"product": "crm", "module": "Deals", "metrics": [{"fn": "count"}], "group_by": ["Stage"]})
		rows = {r["Stage"]: r["count"] for r in json.loads(res.text)["rows"]}
		self.assertEqual(rows, {"Closed Won": 1, "Qualification": 1})

	def test_get_record_with_line_items(self):
		res = tools.execute(_ctx(), "zoho_get", {"product": "books", "module": "invoices", "id": "1002"})
		self.assertIn("INV-002", res.text)
		self.assertEqual(res.display["rows"][0]["name"], "Widget")

	def test_zoho_error_reaches_the_model(self):
		res = tools.execute(_ctx(), "zoho_list", {"product": "books", "module": "bills"})
		self.assertTrue(res.text.startswith("ERROR: Zoho: You are not authorized"))

	def test_expired_token_is_refreshed_once(self):
		self.fake.expired_once = True
		with patch.object(auth, "_token_request", return_value={"access_token": "token-2", "expires_in": 3600}) as tok:
			res = tools.execute(_ctx(), "zoho_list", {"product": "books", "module": "invoices"})
		self.assertEqual(tok.call_count, 1)
		self.assertEqual(json.loads(res.text)["row_count"], 3)

	def test_module_rules_and_role_column(self):
		s = frappe.get_doc("Bee AI Settings")
		s.append("zoho_rules", {"product": "Zoho Books", "module": "invoices", "allow_read": 0})
		s.save()
		try:
			res = tools.execute(_ctx(), "zoho_list", {"product": "books", "module": "invoices"})
			self.assertIn("not enabled for Bee AI", res.text)
			s.zoho_module_mode = "Only modules listed below"
			s.save()
			self.assertNotIn("zoho_list", [t["function"]["name"] for t in tools.get_tool_schemas(_ctx())] if zoho.allowed_modules(_ctx(), "books") else [])
		finally:
			s = frappe.get_doc("Bee AI Settings")
			s.set("zoho_rules", [])
			s.zoho_module_mode = "All modules of the ticked products"
			s.save()
		access = {"can_zoho": False}
		ctx = _ctx()
		ctx.access = dict(ctx.access, **access)
		self.assertEqual(zoho.tool_schemas(ctx), [])
		self.assertIn("not available", tools.execute(ctx, "zoho_list", {"product": "books", "module": "invoices"}).text)

	def test_authorize_url_uses_region_and_read_scopes(self):
		url = auth.get_authorize_url()
		self.assertTrue(url.startswith("https://accounts.zoho.in/oauth/v2/auth?"))
		self.assertIn("ZohoBooks.invoices.READ", url)
		self.assertIn("ZohoCRM.coql.READ", url)
		self.assertNotIn("ZohoInventory", url)
		self.assertIn("access_type=offline", url)

	def test_callback_saves_token_and_picks_only_organization(self):
		frappe.cache().set_value(auth.STATE_PREFIX + "st1", "Administrator", expires_in_sec=60)
		frappe.db.set_single_value("Bee AI Settings", {"zoho_books_org": "", "zoho_books_org_name": ""})
		token = {"access_token": "token-3", "refresh_token": "refresh-2", "api_domain": "https://www.zohoapis.in", "expires_in": 3600}
		orgs = {"code": 0, "organizations": [{"organization_id": 60002, "name": "Bee Demo Pvt Ltd"}]}
		with patch.object(auth, "_token_request", return_value=token) as tok, patch.object(client, "request", return_value=orgs):
			auth.callback(code="abc", state="st1", **{"accounts-server": "https://accounts.zoho.in", "location": "in"})
		self.assertEqual(tok.call_args[0][0], "https://accounts.zoho.in")
		self.assertEqual(frappe.local.response["type"], "redirect")
		self.assertIn("zoho=connected", frappe.local.response["location"])
		s = frappe.get_doc("Bee AI Settings")
		self.assertEqual(s.get_password("zoho_refresh_token"), "refresh-2")
		self.assertEqual(s.zoho_books_org, "60002")
		self.assertEqual(s.zoho_books_org_name, "Bee Demo Pvt Ltd")
		# A forged or reused state is refused.
		auth.callback(code="abc", state="st1")
		self.assertIn("zoho=failed", frappe.local.response["location"])
		frappe.db.set_single_value("Bee AI Settings", "zoho_books_org", "60001")

	def test_changing_region_disconnects(self):
		s = frappe.get_doc("Bee AI Settings")
		s.zoho_data_center = "Europe (zoho.eu)"
		s.save()
		s.reload()
		self.assertFalse(s.zoho_connected_as)
		self.assertFalse(auth.is_connected(s))
		# restore for other tests
		frappe.db.set_single_value("Bee AI Settings", {"zoho_data_center": "India (zoho.in)", "zoho_api_domain": "https://www.zohoapis.in", "zoho_connected_as": "test"})
		s = frappe.get_doc("Bee AI Settings")
		s.zoho_refresh_token = "refresh-1"
		s.save()

	def test_agent_answers_from_zoho(self):
		calls = []

		def fake_chat(messages, settings, tools=None, max_tokens=None, tool_choice="auto", timeout=None, **kw):
			calls.append(messages)
			if len(calls) == 1:
				self.assertIn("Zoho is connected", messages[0]["content"])
				return {"message": {"role": "assistant", "content": None, "tool_calls": [
					{"id": "c1", "type": "function", "function": {"name": "zoho_aggregate", "arguments": json.dumps({"product": "books", "module": "invoices", "metrics": [{"fn": "sum", "field": "balance"}]})}}
				]}, "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
			return {"message": {"role": "assistant", "content": "Unpaid balance is 2,900.50."}, "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

		with patch("bee_ai.engine.llm.chat", side_effect=fake_chat):
			out = agent.run("zoho me kitna balance baaki hai", session=None, history=[], settings=acc.get_settings(), access=acc.get_user_access())
		self.assertIn("2,900.50", out["answer"])
		tool_msg = next(m for m in calls[1] if m.get("role") == "tool")
		self.assertIn("2900.5", tool_msg["content"])
