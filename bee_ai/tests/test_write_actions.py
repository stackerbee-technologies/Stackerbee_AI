# Create / update / submit / import through the confirm card, and the reply after it.
# Run with: bench --site <site> run-tests --app bee_ai --module bee_ai.tests.test_write_actions

import json

import frappe
from frappe.tests.utils import FrappeTestCase

from bee_ai import api
from bee_ai.engine import access as acc
from bee_ai.engine import files, tools

TEST_DT = "Bee Test Doc"


def _ctx(question=""):
	settings = acc.get_settings()
	ctx = tools.ToolContext(settings, acc.get_user_access(settings=settings))
	ctx.question = question
	return ctx


def _make_test_doctype():
	"""A small submittable DocType, so submit can be tested without an ERPNext company setup."""
	if frappe.db.exists("DocType", TEST_DT):
		return
	frappe.get_doc(
		{
			"doctype": "DocType",
			"name": TEST_DT,
			"module": "Desk",
			"custom": 1,
			"is_submittable": 1,
			"autoname": "hash",
			"fields": [
				{"fieldname": "title", "fieldtype": "Data", "label": "Title", "reqd": 1},
				{"fieldname": "amount", "fieldtype": "Currency", "label": "Amount"},
				{"fieldname": "remarks", "fieldtype": "Small Text", "label": "Remarks", "allow_on_submit": 1},
			],
			"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1, "submit": 1, "cancel": 1}],
		}
	).insert()


def _attach(csv):
	return frappe.get_doc({"doctype": "File", "file_name": f"bee_{frappe.generate_hash(length=6)}.csv", "content": csv, "is_private": 1}).insert()


class TestBeeAIWriteActions(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		# Tests change Bee AI Settings; keep the site's own settings and put them back afterwards.
		cls._saved_settings = frappe.get_doc("Bee AI Settings").as_dict()
		_make_test_doctype()

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		for key in ("enabled", "answer_language", "write_access_mode", "enable_file_upload", "enable_file_import", "access_rules", "doctype_rules"):
			value = cls._saved_settings.get(key)
			if isinstance(value, list):
				value = [{k: v for k, v in row.items() if k not in ("name", "parent", "creation", "modified")} for row in value]
			settings.set(key, value)
		settings.flags.ignore_mandatory = True
		settings.save()
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Bee AI Settings")
		settings.enabled = 1
		settings.answer_language = "Same as the question"
		settings.set("access_rules", [])
		settings.write_access_mode = "Only DocTypes listed below"
		settings.enable_file_upload = 1
		settings.enable_file_import = 1
		settings.set(
			"doctype_rules",
			[
				{"document_type": TEST_DT, "allow_read": 1, "allow_create": 1, "allow_update": 1, "allow_submit": 1},
				{"document_type": "ToDo", "allow_read": 1, "allow_create": 1, "allow_update": 1},
			],
		)
		settings.save()
		frappe.clear_document_cache("Bee AI Settings", "Bee AI Settings")

	def _draft(self, **values):
		return frappe.get_doc({"doctype": TEST_DT, "title": "bee draft", "amount": 10, **values}).insert()

	# ── Settings decide ──────────────────────────────────────────────────────

	def test_submit_needs_its_own_tick(self):
		settings = frappe.get_doc("Bee AI Settings")
		access = {"allowed": True, "can_write": True}
		self.assertTrue(acc.can_write_doctype(TEST_DT, "submit", access, settings))
		self.assertFalse(acc.can_write_doctype("ToDo", "submit", access, settings))
		self.assertIn("Submit is not ticked for ToDo", acc.write_denied_reason("ToDo", "submit", access, settings))
		self.assertIn("Write ticked", acc.write_denied_reason("ToDo", "create", {"can_write": False}, settings))

	def test_any_doctype_mode_follows_erpnext_roles(self):
		settings = frappe.get_doc("Bee AI Settings")
		settings.set("doctype_rules", [])
		access = {"allowed": True, "can_write": True}
		self.assertFalse(acc.can_write_doctype("Note", "create", access, settings))
		self.assertIn("not listed", acc.write_denied_reason("Note", "create", access, settings))
		settings.write_access_mode = acc.WRITE_ANY
		self.assertTrue(acc.can_write_doctype("Note", "create", access, settings))
		self.assertFalse(acc.can_write_doctype("User", "create", access, settings))
		self.assertFalse(acc.can_write_doctype("Note", "submit", access, settings))  # not submittable

	def test_tool_says_the_exact_reason(self):
		res = tools.execute(_ctx(), "prepare_submit", {"doctype": "ToDo", "name": "x"})
		self.assertTrue(res.text.startswith("ERROR: Cannot submit ToDo: Submit is not ticked"))

	# ── Submit / create / update after Confirm ───────────────────────────────

	def test_submit_existing_draft_in_hinglish(self):
		doc = self._draft()
		res = tools.execute(_ctx(f"{doc.name} ko submit kar do"), "prepare_submit", {"doctype": TEST_DT, "name": doc.name})
		self.assertEqual(res.action["label"], f"Submit {TEST_DT} {doc.name}")
		out = api.confirm_action(res.action["id"])
		self.assertEqual(out["ok"], 1)
		self.assertEqual(out["status"], "Submitted")
		self.assertTrue(out["message"].startswith("Ho gaya."), out["message"])
		self.assertEqual(frappe.db.get_value(TEST_DT, doc.name, "docstatus"), 1)

	def test_already_submitted(self):
		doc = self._draft()
		doc.submit()
		res = tools.execute(_ctx(), "prepare_submit", {"doctype": TEST_DT, "name": doc.name})
		self.assertIn("already submitted", res.text)

	def test_create_and_submit(self):
		res = tools.execute(_ctx("create and submit"), "prepare_document", {"doctype": TEST_DT, "values": {"title": "bee new", "amount": 5}, "submit": True})
		self.assertTrue(res.action["label"].startswith("Create and submit"))
		out = api.confirm_action(res.action["id"])
		self.assertEqual(out["ok"], 1)
		self.assertEqual(out["message"], f"Done. {TEST_DT} {out['name']} created and submitted.")
		self.assertEqual(frappe.db.get_value(TEST_DT, out["name"], "docstatus"), 1)

	def test_update_submitted_only_allow_on_submit_fields(self):
		doc = self._draft()
		doc.submit()
		res = tools.execute(_ctx(), "prepare_document", {"doctype": TEST_DT, "name": doc.name, "values": {"amount": 99}})
		self.assertIn("already submitted", res.text)
		res = tools.execute(_ctx(), "prepare_document", {"doctype": TEST_DT, "name": doc.name, "values": {"remarks": "paid"}})
		out = api.confirm_action(res.action["id"])
		self.assertEqual(out["ok"], 1, out)
		self.assertEqual(frappe.db.get_value(TEST_DT, doc.name, "remarks"), "paid")

	def test_failure_returns_erpnext_message_and_rolls_back(self):
		doc = self._draft()
		res = tools.execute(_ctx(), "prepare_submit", {"doctype": TEST_DT, "name": doc.name})
		frappe.db.set_value(TEST_DT, doc.name, "title", None)  # makes submit fail on a mandatory field
		out = api.confirm_action(res.action["id"])
		self.assertEqual(out["ok"], 0)
		self.assertTrue(out["message"].startswith("Not done"))
		self.assertIn("Title", out["error"])
		self.assertIn("required", out["reason"])
		self.assertEqual(frappe.db.get_value(TEST_DT, doc.name, "docstatus"), 0)
		# Still pending, so the user can fix it and press Try again.
		frappe.db.set_value(TEST_DT, doc.name, "title", "fixed")
		self.assertEqual(api.confirm_action(res.action["id"])["ok"], 1)

	def test_history_tells_the_ai_what_happened(self):
		meta = {"action": {"label": "Submit X 1", "state": "failed", "result": {"error": "Title is required", "reason": "Some required fields are empty."}}}
		text = api._action_outcome(json.dumps(meta))
		self.assertIn("FAILED", text)
		self.assertIn("Title is required", text)
		self.assertEqual(api._action_outcome(None), "")

	# ── Import from a file ───────────────────────────────────────────────────

	def test_import_create_and_submit(self):
		f = _attach("Name,Amt\nbee imp A,100\nbee imp B,200\n,300\n")
		ctx = _ctx("is file ko import karke submit kar do")
		ctx.file_name, ctx.file_info = f.name, files.load(f.name)
		res = tools.execute(ctx, "prepare_import", {"doctype": TEST_DT, "mapping": {"Name": "title", "Amt": "amount"}, "submit": True})
		self.assertEqual(res.action["kind"], "import", res.text)
		out = api.confirm_action(res.action["id"])
		self.assertEqual(out["ok"], 1)
		self.assertEqual(out["partial"], 1)
		self.assertEqual(len(out["records"]), 2)
		self.assertTrue(out["failed"][0].startswith("Row 4:"), out["failed"])
		self.assertTrue(out["message"].startswith("Ho gaya."), out["message"])
		self.assertEqual({frappe.db.get_value(TEST_DT, n, "docstatus") for n in out["records"]}, {1})

	def test_import_update_by_id(self):
		a = frappe.get_doc({"doctype": "ToDo", "description": "bee upd a"}).insert()
		b = frappe.get_doc({"doctype": "ToDo", "description": "bee upd b"}).insert()
		f = _attach(f"ID,Status\n{a.name},Closed\n{b.name},Cancelled\nnot-a-todo,Closed\n")
		ctx = _ctx()
		ctx.file_name, ctx.file_info = f.name, files.load(f.name)
		res = tools.execute(ctx, "prepare_import", {"doctype": "ToDo", "mode": "update", "mapping": {"ID": "name", "Status": "status"}})
		self.assertEqual(res.action["kind"], "import", res.text)
		self.assertIn("existing ToDo", res.action["values"]["Update"])
		out = api.confirm_action(res.action["id"])
		self.assertEqual(frappe.db.get_value("ToDo", a.name, "status"), "Closed")
		self.assertEqual(frappe.db.get_value("ToDo", b.name, "status"), "Cancelled")
		self.assertEqual(len(out["records"]), 2)
		self.assertIn("not-a-todo", out["failed"][0])

	def test_import_off_says_which_setting(self):
		frappe.db.set_single_value("Bee AI Settings", "enable_file_import", 0)
		frappe.clear_document_cache("Bee AI Settings", "Bee AI Settings")
		ctx = _ctx()
		self.assertIn("Import Rows from Excel/CSV is off", files.import_block_reason(ctx))
