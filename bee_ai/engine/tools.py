"""Data tools the AI model can call.

Every read goes through frappe.get_list / frappe.get_doc as the logged-in user, so ERPNext role permissions,
user permissions and "only if owner" rules apply automatically. Bee AI Settings add a second gate on top
(which DocTypes the assistant may read or write). Totals are computed by the database, never by the model.
"""

import difflib
import html
import json
import re
import uuid

import frappe
from frappe.utils import cint, flt, getdate, nowdate

from bee_ai.engine import access as acc

STANDARD_FIELDS = {
	"name": ("ID", "Data"),
	"owner": ("Created By", "Link"),
	"creation": ("Created On", "Datetime"),
	"modified": ("Last Updated On", "Datetime"),
	"modified_by": ("Last Updated By", "Link"),
	"docstatus": ("Document Status", "Int"),
	"idx": ("Row No", "Int"),
}
CHILD_STANDARD_FIELDS = {"parent": ("Parent", "Data"), "parenttype": ("Parent Type", "Data")}

QUERYABLE_TYPES = {
	"Data", "Link", "Dynamic Link", "Select", "Date", "Datetime", "Time", "Currency", "Float", "Int",
	"Percent", "Check", "Small Text", "Text", "Long Text", "Phone", "Read Only", "Rating", "Duration",
	"Autocomplete", "Text Editor", "Markdown Editor",
}
DESCRIBE_TYPES = QUERYABLE_TYPES - {"Long Text", "Text", "Text Editor", "Markdown Editor"}
NUMERIC_TYPES = {"Currency", "Float", "Int", "Percent", "Rating", "Duration"}
WRITABLE_TYPES = {
	"Data", "Link", "Dynamic Link", "Select", "Date", "Datetime", "Time", "Currency", "Float", "Int",
	"Percent", "Check", "Small Text", "Text", "Long Text", "Text Editor", "Phone", "Autocomplete", "Rating",
}
OPERATORS = {
	"=": "=", "==": "=", "!=": "!=", "<>": "!=", ">": ">", "<": "<", ">=": ">=", "<=": "<=",
	"like": "like", "not like": "not like", "in": "in", "not in": "not in", "between": "between",
	"is": "is", "contains": "like", "starts with": "like",
}
AGG_FUNCS = {"count", "sum", "avg", "min", "max"}
PERIODS = {"day", "week", "month", "quarter", "year"}

SYNONYMS = {
	"bill": "invoice", "bills": "invoice", "sale": "sales", "vendor": "supplier", "vendors": "supplier",
	"client": "customer", "clients": "customer", "buyer": "customer", "staff": "employee",
	"employees": "employee", "inventory": "stock", "product": "item", "products": "item", "sku": "item",
	"po": "purchase order", "so": "sales order", "dn": "delivery note", "grn": "purchase receipt",
	"receivable": "sales invoice", "payable": "purchase invoice", "payment": "payment entry",
	"warehouse stock": "bin", "stock balance": "bin", "leave": "leave application", "quote": "quotation",
	"enquiry": "lead", "deal": "opportunity", "expense": "expense claim", "salary": "salary slip",
}


COMMON = {
	"Sales Invoice", "Sales Order", "Quotation", "Delivery Note", "Customer", "Lead", "Opportunity",
	"Purchase Invoice", "Purchase Order", "Purchase Receipt", "Supplier", "Payment Entry", "Journal Entry",
	"Item", "Bin", "Stock Ledger Entry", "Warehouse", "Employee", "Attendance", "Leave Application",
	"Salary Slip", "Project", "Task", "ToDo", "Expense Claim", "Material Request", "Stock Entry",
}


class ToolError(Exception):
	pass


class ToolResult:
	def __init__(self, text, display=None, action=None):
		self.text = text
		self.display = display
		self.action = action


# ─────────────────────────────────────────────────────────────────────────────
# Tool schemas (kept short on purpose: every word here is sent with every request)
# ─────────────────────────────────────────────────────────────────────────────

_FILTERS_SCHEMA = {
	"type": "array",
	"description": 'List of [field, operator, value]. Operators: = != > < >= <= like "not like" in "not in" between is. '
	'"is" takes "set"/"not set". Child table fields as "Child DocType.field". Dates YYYY-MM-DD.',
	"items": {"type": "array"},
}


def _fn(name, description, properties, required):
	return {
		"type": "function",
		"function": {
			"name": name,
			"description": description,
			"parameters": {"type": "object", "properties": properties, "required": required},
		},
	}


def get_tool_schemas(ctx):
	tools = [
		_fn(
			"find_doctype",
			"Find which ERPNext DocType (table) holds some data, by keywords. Use when unsure of the exact DocType name.",
			{"query": {"type": "string"}},
			["query"],
		),
		_fn(
			"describe_doctype",
			"Get a DocType's fields (name, type, Select options, Link target) and child tables. Call before filtering on a field you have not seen.",
			{
				"doctype": {"type": "string"},
				"search": {"type": "string", "description": "Optional keyword to show only matching fields"},
			},
			["doctype"],
		),
		_fn(
			"search_records",
			"Find records whose ID/name/title matches text (e.g. a customer or item the user named). Use the returned exact ID in filters.",
			{"doctype": {"type": "string"}, "text": {"type": "string"}},
			["doctype", "text"],
		),
		_fn(
			"list_records",
			"List records. Submittable DocTypes exclude cancelled unless you filter docstatus yourself. The user sees the rows as a table.",
			{
				"doctype": {"type": "string"},
				"fields": {"type": "array", "items": {"type": "string"}, "description": "Field names; child fields as 'Child DocType.field'"},
				"filters": _FILTERS_SCHEMA,
				"order_by": {"type": "string", "description": "e.g. 'posting_date desc'"},
				"limit": {"type": "integer"},
			},
			["doctype"],
		),
		_fn(
			"aggregate",
			"Count/sum/avg/min/max with optional grouping. Use for any total, count, top-N or trend; never add numbers yourself. "
			"Submittable DocTypes count only submitted (docstatus=1) unless you filter docstatus yourself.",
			{
				"doctype": {"type": "string"},
				"metrics": {
					"type": "array",
					"description": 'e.g. [{"fn":"sum","field":"grand_total"},{"fn":"count"}]',
					"items": {"type": "object", "properties": {"fn": {"type": "string"}, "field": {"type": "string"}}},
				},
				"group_by": {"type": "array", "items": {"type": "string"}, "description": "Up to 2 fields"},
				"period": {
					"type": "object",
					"description": 'Group by time: {"field":"posting_date","unit":"day|week|month|quarter|year"}',
					"properties": {"field": {"type": "string"}, "unit": {"type": "string"}},
				},
				"filters": _FILTERS_SCHEMA,
				"order_by": {"type": "string", "description": "A metric alias like 'sum_grand_total desc' or a group field"},
				"limit": {"type": "integer"},
			},
			["doctype", "metrics"],
		),
		_fn(
			"get_document",
			"Read one record with its child table rows (e.g. items of an invoice).",
			{"doctype": {"type": "string"}, "name": {"type": "string"}},
			["doctype", "name"],
		),
	]

	if cint(ctx.settings.enable_report_tool):
		tools += [
			_fn(
				"find_report",
				"Find standard ERPNext reports (e.g. Accounts Receivable, Stock Balance, General Ledger) by keyword.",
				{"query": {"type": "string"}},
				["query"],
			),
			_fn(
				"run_report",
				"Run a report. Company and date filters default to the user's company and current fiscal year if omitted.",
				{"report_name": {"type": "string"}, "filters": {"type": "object"}},
				["report_name"],
			),
		]

	if ctx.can_write:
		allowed = "any DocType the user's ERPNext role may edit" if ctx.write_any else ", ".join(ctx.writable)
		tools.append(
			_fn(
				"prepare_document",
				"Create a record, or change an existing one (pass name). Nothing is saved until the user clicks Confirm. "
				f"Allowed: {allowed}.",
				{
					"doctype": {"type": "string"},
					"name": {"type": "string", "description": "Existing record ID, only when updating"},
					"values": {
						"type": "object",
						"description": 'Field values. Child rows as {"items":[{"item_code":"X","qty":2}]}',
					},
					"submit": {"type": "boolean", "description": "Also submit after saving. Only when the user asks to submit."},
				},
				["doctype", "values"],
			)
		)
		tools.append(
			_fn(
				"prepare_submit",
				"Submit an existing draft (e.g. a Payment Entry or Sales Invoice) after the user clicks Confirm.",
				{"doctype": {"type": "string"}, "name": {"type": "string", "description": "Record ID"}},
				["doctype", "name"],
			)
		)
	from bee_ai.engine import features

	tools += features.tool_schemas(ctx)
	from bee_ai.connectors.zoho import tools as zoho

	tools += zoho.tool_schemas(ctx)
	return tools


# ─────────────────────────────────────────────────────────────────────────────
# Context passed to every tool
# ─────────────────────────────────────────────────────────────────────────────


class ToolContext:
	def __init__(self, settings, access):
		self.settings = settings
		self.access = access
		self.user = frappe.session.user
		self.max_rows_ai = cint(settings.max_rows_to_ai) or 25
		self.max_rows_display = cint(settings.max_rows_display) or 200
		self.writable = acc.writable_doctypes(access, settings)
		self.write_any = acc.write_any(access, settings)
		self.can_write = bool(self.writable) or self.write_any
		self.trace = []


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _compact(obj):
	return json.dumps(obj, default=str, separators=(",", ":"), ensure_ascii=False)


def _clean_value(v):
	if isinstance(v, float):
		return round(v, 2)
	if hasattr(v, "isoformat"):
		return str(v)
	if isinstance(v, str) and len(v) > 60:
		if "<" in v and ">" in v:
			v = frappe.utils.strip_html(v).strip()
		if len(v) > 300:
			v = v[:300] + "…"
	return v


def _clean_rows(rows):
	return [{k: _clean_value(v) for k, v in r.items()} for r in rows]


def _all_doctypes():
	key = "bee_ai:doctype_index"
	data = frappe.cache().get_value(key, expires=True)
	if data is None:
		data = frappe.get_all(
			"DocType",
			filters={"issingle": 0},
			fields=["name", "module", "istable", "is_submittable"],
			limit_page_length=0,
		)
		frappe.cache().set_value(key, data, expires_in_sec=3600)
	return data


def _resolve_doctype(name):
	"""Accept 'sales invoice', 'Sales Invoices', 'tabSales Invoice'."""
	if not name:
		raise ToolError("doctype is required")
	name = str(name).strip().strip("`")
	if name.startswith("tab"):
		name = name[3:]
	if frappe.db.exists("DocType", name):
		return frappe.db.get_value("DocType", name, "name")
	names = [d["name"] for d in _all_doctypes()]
	lower = {n.lower(): n for n in names}
	for cand in (name.lower(), name.lower().rstrip("s")):
		if cand in lower:
			return lower[cand]
	close = difflib.get_close_matches(name, names, n=3, cutoff=0.75)
	hint = f" Did you mean: {', '.join(close)}?" if close else " Use find_doctype."
	raise ToolError(f"DocType '{name}' not found.{hint}")


def _parents_of(child_doctype):
	return frappe.get_all(
		"DocField",
		filters={"fieldtype": ["in", ["Table", "Table MultiSelect"]], "options": child_doctype, "parenttype": ["!=", "Customize Form"]},
		pluck="parent",
		distinct=True,
	) + frappe.get_all(
		"Custom Field",
		filters={"fieldtype": ["in", ["Table", "Table MultiSelect"]], "options": child_doctype},
		pluck="dt",
		distinct=True,
	)


def _check_read(ctx, doctype):
	"""Bee AI gate + Frappe role permission. For child tables, the parent must be readable."""
	meta = frappe.get_meta(doctype)
	if meta.issingle:
		raise ToolError(f"{doctype} is a settings page, not a list of records.")
	if not acc.can_read_doctype(doctype, ctx.settings):
		raise ToolError(f"Access to {doctype} is not enabled for the assistant.")
	if meta.istable:
		return meta
	if not frappe.has_permission(doctype, "read"):
		raise ToolError(f"You do not have permission to read {doctype}.")
	return meta


def _permitted_fieldnames(meta, ptype="read", parenttype=None):
	"""Fieldnames the user may read/write, honouring permlevels. Child tables use their parent's permissions."""
	try:
		names = set(meta.get_permitted_fieldnames(parenttype=parenttype, permission_type=ptype))
	except TypeError:
		names = set(meta.get_permitted_fieldnames(parenttype=parenttype))
	except Exception:
		names = {df.fieldname for df in meta.fields if not cint(df.permlevel)}
	# Table fields hold no value, so Frappe leaves them out of the list; add those at an accessible permlevel.
	try:
		if meta.get_permissions(parenttype=parenttype):
			levels = set(meta.get_permlevel_access(permission_type=ptype, parenttype=parenttype))
		else:
			levels = None
	except Exception:
		levels = {0}
	names |= {df.fieldname for df in meta.get_table_fields() if levels is None or df.permlevel in levels}
	return names


class FieldResolver:
	"""Validates 'field' / 'Child DocType.field' / 'child_table_field.field' references for one main DocType."""

	def __init__(self, ctx, doctype):
		self.ctx = ctx
		self.doctype = doctype
		self.meta = frappe.get_meta(doctype)
		self.permitted = {doctype: _permitted_fieldnames(self.meta)}
		self.children = {}  # child doctype -> table fieldname
		self.table_fields = {}  # table fieldname -> child doctype
		for df in self.meta.get_table_fields():
			if df.fieldname in self.permitted[doctype]:
				self.children[df.options] = df.fieldname
				self.table_fields[df.fieldname] = df.options
		self.used_children = set()

	def resolve(self, ref):
		"""Returns (doctype, fieldname, label, fieldtype, options)."""
		ref = str(ref or "").strip().strip("`")
		if not ref:
			raise ToolError("Empty field name.")
		if ref.startswith("tab"):
			ref = ref[3:]
		dt, fname = self.doctype, ref
		if "." in ref:
			left, fname = ref.rsplit(".", 1)
			left = left.strip("`").strip()
			if left.startswith("tab"):
				left = left[3:]
			if left == self.doctype:
				dt = self.doctype
			elif left in self.children:
				dt = left
			elif left in self.table_fields:
				dt = self.table_fields[left]
			else:
				raise ToolError(
					f"'{left}' is not a child table of {self.doctype}. Child tables: {', '.join(self.children) or 'none'}."
				)
		fname = fname.strip("`").strip()
		meta = frappe.get_meta(dt)
		if dt != self.doctype:
			self.used_children.add(dt)
			if dt not in self.permitted:
				self.permitted[dt] = _permitted_fieldnames(meta, parenttype=self.doctype)

		if fname in STANDARD_FIELDS:
			label, ftype = STANDARD_FIELDS[fname]
			return dt, fname, label, ftype, None
		if dt != self.doctype and fname in CHILD_STANDARD_FIELDS:
			label, ftype = CHILD_STANDARD_FIELDS[fname]
			return dt, fname, label, ftype, None

		df = meta.get_field(fname)
		if df and df.fieldtype not in QUERYABLE_TYPES:
			raise ToolError(f"Field '{fname}' ({df.fieldtype}) on {dt} cannot be used in a query.")
		if df and fname not in self.permitted[dt]:
			raise ToolError(f"You do not have permission to see '{fname}' on {dt}.")
		if not df or getattr(df, "is_virtual", 0):
			candidates = [
				f.fieldname for f in meta.fields if f.fieldtype in QUERYABLE_TYPES and f.fieldname in self.permitted[dt]
			]
			by_label = [f.fieldname for f in meta.fields if f.label and f.label.lower() == fname.lower().replace("_", " ")]
			close = by_label + difflib.get_close_matches(fname, candidates, n=4, cutoff=0.6)
			hint = f" Did you mean: {', '.join(dict.fromkeys(close))}?" if close else f" Use describe_doctype('{dt}')."
			raise ToolError(f"Unknown field '{fname}' on {dt}.{hint}")
		return dt, fname, df.label or fname, df.fieldtype, df.options

	@staticmethod
	def sql(dt, fname):
		return f"`tab{dt}`.`{fname}`"


def _parse_filters(resolver, filters):
	out = []
	if not filters:
		return out
	if isinstance(filters, str):
		try:
			filters = json.loads(filters)
		except Exception:
			raise ToolError("filters must be a JSON list of [field, operator, value].")
	if isinstance(filters, dict):
		filters = [[k, "=", v] for k, v in filters.items()]
	if not isinstance(filters, list):
		raise ToolError("filters must be a list of [field, operator, value].")
	# Accept a single filter given as a flat list.
	if len(filters) == 3 and isinstance(filters[0], str) and isinstance(filters[1], str) and filters[1].lower() in OPERATORS:
		filters = [filters]

	for f in filters:
		if isinstance(f, dict):
			f = [f.get("field"), f.get("op") or f.get("operator") or "=", f.get("value")]
		if not isinstance(f, list | tuple) or len(f) not in (2, 3):
			raise ToolError(f"Bad filter {f!r}. Use [field, operator, value].")
		if len(f) == 2:
			f = [f[0], "=", f[1]]
		field, op, value = f
		op_raw = str(op).strip().lower()
		if op_raw not in OPERATORS:
			raise ToolError(f"Unsupported operator '{op}'.")
		op = OPERATORS[op_raw]
		dt, fname, _label, _ftype, _opts = resolver.resolve(field)
		if op_raw == "contains":
			value = f"%{value}%"
		elif op_raw == "starts with":
			value = f"{value}%"
		if op in ("in", "not in"):
			if isinstance(value, str):
				value = [v.strip() for v in value.split(",") if v.strip()]
			if not isinstance(value, list):
				value = [value]
		if op == "between":
			if not isinstance(value, list) or len(value) != 2:
				raise ToolError("between needs [from, to].")
		if op == "is":
			value = "not set" if str(value).lower() in ("not set", "null", "none", "empty") else "set"
		if op in ("like", "not like") and isinstance(value, str) and "%" not in value:
			value = f"%{value}%"
		out.append([dt, fname, op, value])
	return out


def _has_docstatus_filter(filters, doctype):
	return any(f[1] == "docstatus" for f in filters)


def _parse_order(order_by, allowed_aliases, resolver=None):
	if not order_by:
		return None
	parts = []
	for chunk in str(order_by).split(","):
		bits = chunk.strip().split()
		if not bits:
			continue
		col = bits[0].strip("`")
		direction = bits[1].lower() if len(bits) > 1 else "asc"
		if direction not in ("asc", "desc"):
			direction = "asc"
		if col in allowed_aliases:
			parts.append(f"`{col}` {direction}" if allowed_aliases[col] is None else f"{allowed_aliases[col]} {direction}")
		elif resolver:
			dt, fname, *_ = resolver.resolve(col)
			parts.append(f"{resolver.sql(dt, fname)} {direction}")
		else:
			raise ToolError(f"Cannot sort by '{col}'. Use one of: {', '.join(allowed_aliases)}.")
	return ", ".join(parts) or None


def _main_for_child(ctx, doctype):
	"""If the model asks for a child table directly, query through its parent so permissions still apply."""
	meta = frappe.get_meta(doctype)
	if not meta.istable:
		return doctype, None
	parents = [p for p in _parents_of(doctype) if acc.can_read_doctype(p, ctx.settings)]
	if len(parents) == 1:
		return parents[0], doctype
	raise ToolError(
		f"{doctype} is a child table. Query its parent DocType ({', '.join(parents[:6]) or 'unknown'}) "
		f"with fields like '{doctype}.fieldname'."
	)


def _column(key, label, fieldtype, options=None, doctype=None):
	col = {"key": key, "label": label, "fieldtype": fieldtype}
	if fieldtype in ("Link",) and options:
		col["options"] = options
	if key == "name" and doctype:
		col["fieldtype"] = "Link"
		col["options"] = doctype
	return col


# ─────────────────────────────────────────────────────────────────────────────
# Tools
# ─────────────────────────────────────────────────────────────────────────────


def find_doctype(ctx, query):
	words = re.findall(r"[a-z0-9]+", str(query or "").lower())
	if not words:
		raise ToolError("query is required")
	expanded = set(words)
	joined = " ".join(words)
	for k, v in SYNONYMS.items():
		if k in words or k == joined:
			expanded.update(v.split())
	expanded |= {w.rstrip("s") for w in expanded if len(w) > 3}

	scored = []
	for d in _all_doctypes():
		name_words = set(re.findall(r"[a-z0-9]+", d["name"].lower()))
		score = len(expanded & name_words)
		if d["name"].lower() == joined:
			score += 5
		# The bonus only breaks ties between real matches; it must not list unrelated DocTypes.
		if score and d["name"] in COMMON:
			score += 0.6
		if score:
			if d["istable"]:
				score -= 0.5
			scored.append((score, d))
	scored.sort(key=lambda x: (-x[0], len(x[1]["name"])))

	results = []
	for _s, d in scored:
		if len(results) >= 8:
			break
		try:
			if not acc.can_read_doctype(d["name"], ctx.settings):
				continue
			if not d["istable"] and not frappe.has_permission(d["name"], "read"):
				continue
		except Exception:
			continue
		item = {"doctype": d["name"]}
		if d["is_submittable"]:
			item["submittable"] = 1
		if d["istable"]:
			item["child_of"] = _parents_of(d["name"])[:3]
		results.append(item)
	if not results:
		return ToolResult(f"No readable DocType matches '{query}'." + _field_matches(ctx, expanded))
	# Include the best match's fields so the next step can query it directly (saves a describe_doctype round).
	best = next((r for r in results if "child_of" not in r), None)
	if best:
		try:
			fields = describe_doctype(ctx, best["doctype"], cap=30).text
		except Exception:
			fields = ""
		return ToolResult(_compact(results) + (f"\nBest match: {fields}" if fields else ""))
	return ToolResult(_compact(results))


def _field_matches(ctx, words):
	"""No DocType has the words in its name: look for fields with that label instead (e.g. 'division' on Customer)."""
	words = [w for w in words if len(w) > 3][:4]
	if not words:
		return ""
	cond = " or ".join(["label like %s"] * len(words))
	rows = frappe.db.sql(
		f"""select parent, fieldname, label from `tabDocField` where ({cond}) and fieldtype not in ('Section Break','Column Break','Tab Break','Table')
		union all select dt, fieldname, label from `tabCustom Field` where ({cond})""",
		[f"%{w}%" for w in words] * 2,
		as_dict=True,
	)
	hits = []
	for r in rows:
		if len(hits) >= 8:
			break
		try:
			if acc.can_read_doctype(r.parent, ctx.settings) and frappe.has_permission(r.parent, "read"):
				hits.append(f"{r.parent}.{r.fieldname} ({r.label})")
		except Exception:
			continue
	return (" Fields with that name: " + ", ".join(hits)) if hits else ""


def describe_doctype(ctx, doctype, search=None, cap=None):
	doctype = _resolve_doctype(doctype)
	meta = _check_read(ctx, doctype)
	parents = _parents_of(doctype) if meta.istable else []
	permitted = _permitted_fieldnames(meta, parenttype=parents[0] if parents else None)
	search = (search or "").lower().strip()

	fields = []
	for df in meta.fields:
		if df.fieldtype not in DESCRIBE_TYPES or df.fieldname not in permitted or getattr(df, "is_virtual", 0):
			continue
		if search and search not in df.fieldname.lower() and search not in (df.label or "").lower():
			continue
		fields.append(df)

	# Prioritise the fields people usually ask about, then cap to keep tokens low.
	def rank(df):
		return (
			-(cint(df.in_list_view) + cint(df.in_standard_filter) + cint(df.reqd) + cint(df.bold)),
			cint(df.hidden),
			df.fieldname.startswith("base_"),
			df.idx,
		)

	cap = cint(cap) or (40 if search else 45)
	total = len(fields)
	fields = sorted(fields, key=rank)[:cap]
	fields.sort(key=lambda df: df.idx)

	parts = []
	for df in fields:
		s = df.fieldname
		if df.fieldtype == "Select" and df.options:
			opts = [o for o in df.options.split("\n") if o.strip()]
			s += f"(Select:{'|'.join(opts[:25])})"
		elif df.fieldtype == "Link":
			s += f"(Link>{df.options})"
		elif df.fieldtype in ("Data", "Small Text", "Read Only"):
			pass
		else:
			s += f"({df.fieldtype})"
		parts.append(s)

	info = [f"DocType {doctype}."]
	if meta.istable:
		info.append(f"Child table of: {', '.join(parents[:5])}. Query the parent with '{doctype}.field'.")
	if meta.is_submittable:
		info.append("Submittable: docstatus 0=Draft 1=Submitted 2=Cancelled.")
	if meta.title_field:
		info.append(f"Title field: {meta.title_field}.")
	info.append("Fields: name, " + ", ".join(parts) + (f" (+{total - len(fields)} more; use search)" if total > len(fields) else ""))
	tables = [f"{df.fieldname}->{df.options}" for df in meta.get_table_fields() if df.fieldname in permitted]
	if tables and not search:
		info.append("Child tables: " + ", ".join(tables))
	return ToolResult(" ".join(info))


def search_records(ctx, doctype, text):
	doctype = _resolve_doctype(doctype)
	meta = _check_read(ctx, doctype)
	if meta.istable:
		raise ToolError(f"{doctype} is a child table; search its parent instead.")
	text = str(text or "").strip()
	if not text:
		raise ToolError("text is required")
	permitted = _permitted_fieldnames(meta)
	search_fields = ["name"]
	for f in [meta.title_field] + (meta.search_fields or "").split(","):
		f = (f or "").strip()
		df = meta.get_field(f) if f else None
		if df and df.fieldtype in ("Data", "Link", "Select", "Read Only", "Small Text") and f in permitted:
			search_fields.append(f)
	search_fields = list(dict.fromkeys(search_fields))[:5]
	title = meta.title_field if meta.title_field in search_fields else None

	or_filters = [[doctype, f, "like", f"%{text}%"] for f in search_fields]
	rows = frappe.get_list(
		doctype,
		fields=list(dict.fromkeys(["name"] + ([title] if title else []) + search_fields[1:3])),
		or_filters=or_filters,
		limit_page_length=8,
		order_by="modified desc",
	)
	if not rows and len(text) > 3:
		# Retry word by word for partial names like "rahul traders pvt" -> "Rahul Traders".
		words = [w for w in re.split(r"\s+", text) if len(w) > 2]
		if words:
			rows = frappe.get_list(
				doctype,
				fields=["name"] + ([title] if title else []),
				filters=[[doctype, title or "name", "like", f"%{words[0]}%"]],
				limit_page_length=8,
			)
	if not rows:
		return ToolResult(f"No {doctype} matches '{text}'.")
	return ToolResult(_compact(_clean_rows(rows)))


def _default_fields(meta, permitted):
	fields = ["name"]
	tf = meta.get_field(meta.title_field) if meta.title_field else None
	if tf and tf.fieldtype in QUERYABLE_TYPES and meta.title_field in permitted:
		fields.append(meta.title_field)
	for df in meta.fields:
		if len(fields) >= 6:
			break
		if cint(df.in_list_view) and df.fieldtype in QUERYABLE_TYPES and df.fieldname in permitted:
			fields.append(df.fieldname)
	if meta.is_submittable and "status" not in fields and meta.get_field("status"):
		fields.append("status")
	return list(dict.fromkeys(fields))


def list_records(ctx, doctype, fields=None, filters=None, order_by=None, limit=None):
	doctype = _resolve_doctype(doctype)
	doctype, child = _main_for_child(ctx, doctype)
	meta = _check_read(ctx, doctype)
	resolver = FieldResolver(ctx, doctype)

	if isinstance(fields, str):
		fields = [f.strip() for f in fields.split(",") if f.strip()]
	if not fields:
		fields = _default_fields(meta, resolver.permitted[doctype])
	if child:
		fields = [f if "." in f or f in STANDARD_FIELDS else f"{child}.{f}" for f in fields]
	fields = fields[:12]

	select, columns, seen = [], [], set()
	for ref in fields:
		dt, fname, label, ftype, opts = resolver.resolve(ref)
		alias = fname if fname not in seen else f"{frappe.scrub(dt)}_{fname}"
		seen.add(alias)
		select.append(f"{resolver.sql(dt, fname)} as `{alias}`")
		columns.append(_column(alias, label, ftype, opts, doctype if (fname == "name" and dt == doctype) else None))

	flt_list = _parse_filters(resolver, filters)
	applied = []
	if meta.is_submittable and not _has_docstatus_filter(flt_list, doctype):
		flt_list.append([doctype, "docstatus", "!=", 2])
		applied.append("cancelled excluded")

	aliases = {c["key"]: None for c in columns}
	order = _parse_order(order_by, aliases, resolver) or f"`tab{doctype}`.`modified` desc"
	limit = min(cint(limit) or 20, ctx.max_rows_display)

	rows = frappe.get_list(
		doctype,
		fields=select,
		filters=flt_list,
		order_by=order,
		limit_page_length=limit,
		distinct=bool(resolver.used_children),
	)
	rows = _clean_rows(rows)
	result = {"row_count": len(rows)}
	if len(rows) == limit:
		result["total_matching"] = _count(doctype, flt_list, resolver)
	if applied:
		result["defaults_applied"] = applied
	result["rows"] = rows[: ctx.max_rows_ai]
	if len(rows) > ctx.max_rows_ai:
		result["note"] = f"Only first {ctx.max_rows_ai} rows shown to you; the user sees all {len(rows)} in the table."

	display = {"type": "table", "doctype": doctype, "columns": columns, "rows": rows} if rows else None
	return ToolResult(_compact(result), display=display)


def _count(doctype, flt_list, resolver):
	try:
		res = frappe.get_list(
			doctype,
			fields=[f"count(distinct `tab{doctype}`.`name`) as cnt"],
			filters=flt_list,
			limit_page_length=1,
		)
		return cint(res[0].get("cnt")) if res else None
	except Exception:
		return None


def _period_exprs(col, unit):
	"""Time buckets. Written with extract(...) so Frappe's query builder accepts them."""
	if unit == "day":
		return [(col, "day")]
	if unit == "week":
		return [(f"extract(year from {col})", "year"), (f"extract(week from {col})", "week")]
	if unit == "month":
		return [(f"extract(year_month from {col})", "ym")]
	if unit == "quarter":
		return [(f"extract(year from {col})", "year"), (f"extract(quarter from {col})", "quarter")]
	return [(f"extract(year from {col})", "year")]


def _period_label(r):
	if "ym" in r and r["ym"] is not None:
		v = cint(r.pop("ym"))
		return f"{v // 100}-{v % 100:02d}"
	if "quarter" in r:
		return f"{r.pop('year', '')}-Q{r.pop('quarter')}"
	if "week" in r:
		return f"{r.pop('year', '')}-W{cint(r.pop('week')):02d}"
	if "day" in r:
		return str(r.pop("day"))
	if "year" in r:
		return str(r.pop("year"))
	return None


def aggregate(ctx, doctype, metrics=None, group_by=None, period=None, filters=None, order_by=None, limit=None):
	doctype = _resolve_doctype(doctype)
	doctype, child = _main_for_child(ctx, doctype)
	meta = _check_read(ctx, doctype)
	resolver = FieldResolver(ctx, doctype)

	def qualify(ref):
		# When the model asked for a child table directly, bare field names belong to that child.
		if child and ref and "." not in ref and ref not in STANDARD_FIELDS and not meta.get_field(ref):
			return f"{child}.{ref}"
		if child and ref and "." not in ref and ref not in STANDARD_FIELDS and frappe.get_meta(child).get_field(ref):
			return f"{child}.{ref}"
		return ref

	if isinstance(metrics, dict):
		metrics = [metrics]
	if not metrics:
		metrics = [{"fn": "count"}]
	if isinstance(group_by, str):
		group_by = [g.strip() for g in group_by.split(",") if g.strip()]
	group_by = (group_by or [])[:2]

	select, columns, group_sql, aliases = [], [], [], {}
	child_in_select = False

	for g in group_by:
		dt, fname, label, ftype, opts = resolver.resolve(qualify(g))
		child_in_select |= dt != doctype
		alias = fname if fname not in aliases else f"{frappe.scrub(dt)}_{fname}"
		select.append(f"{resolver.sql(dt, fname)} as `{alias}`")
		group_sql.append(resolver.sql(dt, fname))
		columns.append(_column(alias, label, ftype, opts, doctype if (fname == "name" and dt == doctype) else None))
		aliases[alias] = None

	period_aliases = []
	if period:
		if isinstance(period, str):
			period = {"unit": period}
		unit = str(period.get("unit") or "month").lower()
		if unit not in PERIODS:
			raise ToolError(f"period unit must be one of {', '.join(sorted(PERIODS))}.")
		pfield = period.get("field") or next(
			(f for f in ("posting_date", "transaction_date", "date", "attendance_date", "creation") if f == "creation" or meta.get_field(f)),
			"creation",
		)
		dt, fname, _label, ftype, _o = resolver.resolve(qualify(pfield))
		if ftype not in ("Date", "Datetime"):
			raise ToolError(f"'{fname}' is not a date field.")
		for expr, alias in _period_exprs(resolver.sql(dt, fname), unit):
			select.append(f"{expr} as `{alias}`")
			group_sql.append(f"`{alias}`")
			period_aliases.append(alias)

	metric_cols, parent_value_metric, child_metric = [], False, False
	for m in metrics[:4]:
		if isinstance(m, str):
			bits = m.replace("(", " ").replace(")", " ").split()
			m = {"fn": bits[0], "field": bits[1] if len(bits) > 1 else None}
		fn = str(m.get("fn") or m.get("function") or "count").lower()
		if fn not in AGG_FUNCS:
			raise ToolError(f"Unsupported metric '{fn}'. Use count, sum, avg, min, max.")
		ref = m.get("field")
		if fn == "count" and (not ref or ref in ("*", "name")):
			if child:
				expr, alias, label = f"count(`tab{child}`.`name`)", "count", "Count"
				resolver.used_children.add(child)
				child_metric = True
			else:
				expr, alias, label = f"count(distinct `tab{doctype}`.`name`)", "count", "Count"
			ftype = "Int"
		else:
			if not ref:
				raise ToolError(f"{fn} needs a field.")
			dt, fname, flabel, ftype, _o = resolver.resolve(qualify(ref))
			if fn in ("sum", "avg") and ftype not in NUMERIC_TYPES:
				raise ToolError(f"Cannot {fn} '{fname}' ({ftype}). Pick a number/currency field.")
			inner = resolver.sql(dt, fname)
			if dt == doctype and fn != "count":
				parent_value_metric = True
			if dt != doctype:
				child_metric = True
			expr = f"count(distinct {inner})" if fn == "count" else f"{fn}({inner})"
			alias = f"{fn}_{fname}"
			label = {"sum": "Total {0}", "avg": "Average {0}", "min": "Lowest {0}", "max": "Highest {0}", "count": "Number of {0}"}[fn].format(flabel)
			if fn == "sum" and flabel.lower().startswith(("total", "grand total", "net total")):
				label = flabel
			if fn == "count":
				ftype = "Int"
		select.append(f"{expr} as `{alias}`")
		columns.append(_column(alias, label, ftype))
		aliases[alias] = None
		metric_cols.append(alias)

	if parent_value_metric and (child_in_select or child_metric):
		raise ToolError(
			"Do not mix document totals with item-level fields in one call (rows would be double counted). "
			"Use item amounts (e.g. 'Sales Invoice Item.amount') for item-level totals, or make two calls."
		)

	flt_list = _parse_filters(resolver, filters)
	applied = []
	if meta.is_submittable and not _has_docstatus_filter(flt_list, doctype):
		flt_list.append([doctype, "docstatus", "=", 1])
		applied.append("submitted only (docstatus=1)")

	child_filters = [f for f in flt_list if f[0] != doctype]
	if parent_value_metric and child_filters:
		# Joining item rows would repeat each document's total; filter documents by matching items first.
		parent_filters = [f for f in flt_list if f[0] == doctype]
		names = frappe.get_list(doctype, filters=flt_list, pluck="name", distinct=True, limit_page_length=20000)
		if not names:
			return ToolResult(_compact({"rows": [], "row_count": 0, "note": "No matching documents."}))
		flt_list = parent_filters + [[doctype, "name", "in", names]]
	elif child_metric and not any(f[0] != doctype for f in flt_list) and not child_in_select:
		# Make Frappe join the child table even though only aggregate expressions reference it.
		for c in resolver.used_children:
			flt_list.append([c, "name", "is", "set"])

	if period_aliases:
		for a in period_aliases:
			aliases[a] = None
	order = _parse_order(order_by, aliases, None) if order_by else None
	if not order:
		if period_aliases and not group_by:
			order = ", ".join(f"`{a}` asc" for a in period_aliases)
		elif group_sql:
			order = f"`{metric_cols[0]}` desc"
	limit = min(cint(limit) or (60 if group_sql else 1), ctx.max_rows_display)

	rows = frappe.get_list(
		doctype,
		fields=select,
		filters=flt_list,
		group_by=", ".join(group_sql) if group_sql else None,
		order_by=order or f"`tab{doctype}`.`modified` desc",
		limit_page_length=limit,
	)
	rows = _clean_rows(rows)

	if period_aliases:
		for r in rows:
			label = _period_label(r)
			r["period"] = label
		columns.insert(len(group_by), _column("period", "Period", "Data"))
		# Order keys: group fields, period, metrics.
		keys = [c["key"] for c in columns]
		rows = [{k: r.get(k) for k in keys} for r in rows]

	result = {"rows": rows[: ctx.max_rows_ai], "row_count": len(rows)}
	if applied:
		result["defaults_applied"] = applied
	if len(rows) > ctx.max_rows_ai:
		result["note"] = f"Only first {ctx.max_rows_ai} groups shown to you; the user sees all {len(rows)}."

	display = None
	if rows and (group_sql or len(metric_cols) > 1):
		metric_labels = [c["label"] for c in columns if c["key"] in metric_cols]
		by = [c["label"] for c in columns if c["key"] not in metric_cols]
		display = {
			"type": "table",
			"title": " & ".join(metric_labels[:2]) + (f" by {' & '.join(by)}" if by else ""),
			"doctype": doctype,
			"columns": columns,
			"rows": rows,
			"chart": {"label_keys": [c["key"] for c in columns if c["key"] not in metric_cols], "value_keys": metric_cols}
			if group_sql
			else None,
		}
	return ToolResult(_compact(result), display=display)


def get_document(ctx, doctype, name):
	doctype = _resolve_doctype(doctype)
	meta = _check_read(ctx, doctype)
	if meta.istable:
		raise ToolError(f"{doctype} is a child table; open its parent document.")
	if not frappe.db.exists(doctype, name):
		raise ToolError(f"{doctype} '{name}' not found. Use search_records to find the exact ID.")
	doc = frappe.get_doc(doctype, name)
	if not doc.has_permission("read"):
		raise ToolError(f"You do not have permission to read {doctype} {name}.")

	permitted = _permitted_fieldnames(meta)
	out = {"name": doc.name}
	if meta.is_submittable:
		out["docstatus"] = doc.docstatus
	for df in meta.fields:
		if df.fieldtype in DESCRIBE_TYPES and df.fieldname in permitted:
			v = doc.get(df.fieldname)
			if v not in (None, "", 0, 0.0) and not df.fieldname.startswith("base_"):
				out[df.fieldname] = _clean_value(v)
	for tf in meta.get_table_fields():
		if tf.fieldname not in permitted:
			continue
		rows = doc.get(tf.fieldname) or []
		if not rows:
			continue
		cmeta = frappe.get_meta(tf.options)
		cperm = _permitted_fieldnames(cmeta, parenttype=doctype)
		keys = [
			f.fieldname
			for f in cmeta.fields
			if cint(f.in_list_view) and f.fieldtype in DESCRIBE_TYPES and f.fieldname in cperm
		][:8] or [f.fieldname for f in cmeta.fields if f.fieldtype in DESCRIBE_TYPES and f.fieldname in cperm][:6]
		out[tf.fieldname] = [{k: _clean_value(r.get(k)) for k in keys if r.get(k) not in (None, "")} for r in rows[:25]]
		if len(rows) > 25:
			out[tf.fieldname + "_note"] = f"{len(rows)} rows, first 25 shown"
	text = _compact(out)
	if len(text) > 6000:
		text = text[:6000] + "…(truncated)"
	return ToolResult(text)


# ─────────────────────────────────────────────────────────────────────────────
# Reports
# ─────────────────────────────────────────────────────────────────────────────


def find_report(ctx, query):
	words = [w for w in re.findall(r"[a-z0-9]+", str(query or "").lower()) if len(w) > 2]
	if not words:
		raise ToolError("query is required")
	or_filters = [["Report", "name", "like", f"%{w}%"] for w in words]
	rows = frappe.get_all(
		"Report",
		filters={"disabled": 0, "report_type": ["in", ["Script Report", "Query Report", "Report Builder"]]},
		or_filters=or_filters,
		fields=["name", "ref_doctype", "report_type"],
		limit_page_length=30,
	)
	rows.sort(key=lambda r: -sum(w in r.name.lower() for w in words))
	out = []
	for r in rows:
		if len(out) >= 8:
			break
		try:
			if frappe.get_doc("Report", r.name).is_permitted() and acc.can_read_doctype(r.ref_doctype, ctx.settings):
				out.append({"report": r.name, "about": r.ref_doctype})
		except Exception:
			continue
	return ToolResult(_compact(out) if out else f"No report matches '{query}'.")


def _fiscal_year_dates():
	try:
		from erpnext.accounts.utils import get_fiscal_year

		fy = get_fiscal_year(nowdate(), as_dict=True)
		return str(fy.year_start_date), str(fy.year_end_date)
	except Exception:
		d = getdate(nowdate())
		return f"{d.year}-01-01", f"{d.year}-12-31"


def run_report(ctx, report_name, filters=None):
	from frappe.desk.query_report import run

	if not frappe.db.exists("Report", report_name):
		close = difflib.get_close_matches(report_name, frappe.get_all("Report", pluck="name"), n=3, cutoff=0.6)
		raise ToolError(f"Report '{report_name}' not found." + (f" Did you mean: {', '.join(close)}?" if close else ""))
	report = frappe.get_doc("Report", report_name)
	if not report.is_permitted() or not acc.can_read_doctype(report.ref_doctype, ctx.settings):
		raise ToolError(f"You do not have permission to run {report_name}.")

	filters = dict(filters or {}) if isinstance(filters, dict) else {}
	asked = set(filters)
	company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")
	fy_start, _fy_end = _fiscal_year_dates()
	defaults = {
		"company": company,
		"from_date": fy_start,
		"to_date": nowdate(),
		"report_date": nowdate(),
		"period_start_date": fy_start,
		"period_end_date": nowdate(),
		"ageing_based_on": "Due Date",
		"range1": 30, "range2": 60, "range3": 90, "range4": 120,
	}
	for k, v in defaults.items():
		filters.setdefault(k, v)

	try:
		res = run(report_name, filters=filters, ignore_prepared_report=True)
	except Exception as e:
		frappe.clear_last_message()
		raise ToolError(f"Report failed: {str(e)[:200]}. Check required filters.")

	raw_cols = res.get("columns") or []
	columns = []
	for i, c in enumerate(raw_cols):
		if isinstance(c, str):
			# "Label:Fieldtype/Options:Width"
			bits = c.split(":")
			label = bits[0]
			ftype = (bits[1].split("/")[0] if len(bits) > 1 else "Data") or "Data"
			columns.append({"key": frappe.scrub(label) or f"col{i}", "label": label, "fieldtype": ftype})
		else:
			columns.append(
				{
					"key": c.get("fieldname") or frappe.scrub(c.get("label") or f"col{i}"),
					"label": c.get("label") or c.get("fieldname"),
					"fieldtype": c.get("fieldtype") or "Data",
					"options": c.get("options") if c.get("fieldtype") == "Link" else None,
				}
			)
	rows = []
	for r in res.get("result") or []:
		if isinstance(r, dict):
			rows.append({c["key"]: _clean_value(r.get(c["key"])) for c in columns})
		elif isinstance(r, list | tuple):
			rows.append({c["key"]: _clean_value(r[i]) if i < len(r) else None for i, c in enumerate(columns)})
	rows = rows[: ctx.max_rows_display]
	# Drop empty columns to save tokens.
	columns = [c for c in columns if any(r.get(c["key"]) not in (None, "", 0) for r in rows)][:14]
	keys = [c["key"] for c in columns]
	rows = [{k: r.get(k) for k in keys} for r in rows]

	result = {
		"filters_used": {k: v for k, v in filters.items() if k in ("company", "from_date", "to_date") or k in asked},
		"row_count": len(rows),
		"rows": rows[: ctx.max_rows_ai],
	}
	if len(rows) > ctx.max_rows_ai:
		result["note"] = f"Only first {ctx.max_rows_ai} rows shown to you; the user sees all {len(rows)}."
	display = {"type": "table", "title": report_name, "columns": columns, "rows": rows} if rows else None
	text = _compact(result)
	if len(text) > 8000:
		text = text[:8000] + "…(truncated)"
	return ToolResult(text, display=display)


# ─────────────────────────────────────────────────────────────────────────────
# Writes (always need the user's click on Confirm)
# ─────────────────────────────────────────────────────────────────────────────


def _validate_values(meta, values, ptype, permitted):
	clean, problems = {}, []
	for k, v in (values or {}).items():
		df = meta.get_field(k)
		if not df:
			close = difflib.get_close_matches(k, [f.fieldname for f in meta.fields], n=3, cutoff=0.6)
			problems.append(f"unknown field '{k}'" + (f" (did you mean {', '.join(close)}?)" if close else ""))
			continue
		if k not in permitted:
			problems.append(f"no permission to set '{k}'")
			continue
		if df.fieldtype in ("Table", "Table MultiSelect"):
			if not isinstance(v, list):
				problems.append(f"'{k}' must be a list of rows")
				continue
			cmeta = frappe.get_meta(df.options)
			cperm = _permitted_fieldnames(cmeta, "write", parenttype=meta.name)
			rows = []
			for i, row in enumerate(v[:100]):
				crow, cprob = _validate_values(cmeta, row if isinstance(row, dict) else {}, ptype, cperm)
				problems += [f"{k} row {i + 1}: {p}" for p in cprob]
				rows.append(crow)
			clean[k] = rows
			continue
		if df.fieldtype not in WRITABLE_TYPES or cint(df.read_only):
			problems.append(f"'{k}' cannot be set")
			continue
		if df.fieldtype == "Link" and v and not frappe.db.exists(df.options, v):
			problems.append(f"{df.options} '{v}' does not exist (use search_records)")
			continue
		if df.fieldtype == "Select" and v and df.options and v not in df.options.split("\n"):
			problems.append(f"'{v}' is not a valid option for {k}")
			continue
		clean[k] = v
	return clean, problems


def _not_allowed(ctx, doctype, ptype):
	reason = acc.write_denied_reason(doctype, ptype, ctx.access, ctx.settings)
	if reason:
		verb = {"create": "create", "write": "update", "submit": "submit"}[ptype]
		raise ToolError(f"Cannot {verb} {doctype}: {reason} Tell the user this reason exactly.")


def _lang(ctx):
	try:
		from bee_ai.engine.offline import _lang as detect

		return detect(getattr(ctx, "question", "") or "", ctx.settings)
	except Exception:
		return "en"


def _stash_action(ctx, action):
	action.update(id=uuid.uuid4().hex[:16], user=ctx.user, lang=_lang(ctx))
	frappe.cache().set_value(f"bee_ai:action:{action['id']}", action, expires_in_sec=1800)
	return action["id"]


def prepare_document(ctx, doctype, values=None, name=None, submit=False):
	doctype = _resolve_doctype(doctype)
	ptype = "write" if name else "create"
	submit = submit in (True, 1, "1", "true", "True", "yes")
	_not_allowed(ctx, doctype, ptype)
	meta = frappe.get_meta(doctype)
	if submit:
		_not_allowed(ctx, doctype, "submit")
	if isinstance(values, str):
		try:
			values = json.loads(values)
		except Exception:
			raise ToolError("values must be an object of field: value.")
	values = dict(values or {})
	values.pop("doctype", None)
	values.pop("name", None)
	values.pop("docstatus", None)

	submitted = False
	if name:
		if not frappe.db.exists(doctype, name):
			raise ToolError(f"{doctype} '{name}' not found.")
		doc = frappe.get_doc(doctype, name)
		if not doc.has_permission("write"):
			raise ToolError(f"You do not have permission to edit {doctype} {name}.")
		if doc.docstatus == 2:
			raise ToolError(f"{doctype} {name} is cancelled and cannot be edited.")
		if doc.docstatus == 1:
			# Submitted documents only take fields marked "Allow on Submit".
			locked = [k for k in values if meta.get_field(k) and not cint(meta.get_field(k).allow_on_submit)]
			if locked:
				raise ToolError(
					f"{doctype} {name} is already submitted, so {', '.join(locked[:5])} cannot be changed. "
					"Tell the user: cancel and amend it in ERPNext, or change only fields allowed after submit."
				)
			submitted, submit = True, False
	elif not frappe.has_permission(doctype, "create"):
		raise ToolError(f"You do not have permission to create {doctype}.")

	permitted = _permitted_fieldnames(meta, "write")
	clean, problems = _validate_values(meta, values, ptype, permitted)
	if not name:
		missing = [
			df.fieldname
			for df in meta.fields
			if cint(df.reqd) and df.fieldtype not in ("Table", "Table MultiSelect", "Section Break", "Column Break", "Tab Break")
			and not df.default and df.fieldname not in clean and not cint(df.read_only) and not df.fetch_from
		]
		# Common defaults ERPNext fills itself.
		missing = [m for m in missing if m not in ("company", "naming_series", "currency", "conversion_rate", "posting_date", "transaction_date", "price_list_currency", "plc_conversion_rate", "selling_price_list", "buying_price_list")]
		if missing:
			problems.append("missing required: " + ", ".join(missing))
	if problems:
		raise ToolError("Cannot prepare: " + "; ".join(problems[:8]) + ". Ask the user for the missing details.")
	if not clean:
		raise ToolError("No values to set.")

	action_id = _stash_action(
		ctx, {"op": ptype, "doctype": doctype, "name": name, "values": clean, "submit": bool(submit and meta.is_submittable)}
	)

	def _row_text(row):
		parts = [str(v) for k, v in row.items() if v not in (None, "") and k not in ("doctype", "idx")]
		return " · ".join(parts[:4])

	summary = {k: ("; ".join(_row_text(r) for r in v[:6]) + (f" +{len(v) - 6} more" if len(v) > 6 else "") if isinstance(v, list) else v) for k, v in clean.items()}
	verb = "Update" if name else "Create"
	if submit and meta.is_submittable:
		verb += " and submit"
		after = "It will be saved and submitted."
	elif submitted:
		after = "It will update the submitted document."
	else:
		after = "It will be saved" + (" as a draft." if meta.is_submittable else ".")
	return ToolResult(
		_compact({"status": "awaiting user confirmation", "action": f"{verb.lower()} {doctype}", "values": summary})
		+ f" Tell the user to review and click Confirm. {after}",
		action={
			"id": action_id,
			"kind": "doc",
			"label": f"{verb} {doctype}{' ' + name if name else ''}",
			"doctype": doctype,
			"name": name,
			"values": summary,
		},
	)


# Fields worth showing on the Submit card, when the DocType has them.
_SUMMARY_FIELDS = (
	"title", "party_type", "party", "party_name", "customer", "customer_name", "supplier", "supplier_name", "employee_name",
	"posting_date", "transaction_date", "payment_type", "mode_of_payment", "paid_amount", "grand_total", "total_debit", "status",
)


def prepare_submit(ctx, doctype, name):
	doctype = _resolve_doctype(doctype)
	_not_allowed(ctx, doctype, "submit")
	if not name or not frappe.db.exists(doctype, name):
		raise ToolError(f"{doctype} '{name}' not found. Use search_records to get the exact ID.")
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus == 1:
		raise ToolError(f"{doctype} {name} is already submitted. Tell the user, nothing to do.")
	if doc.docstatus == 2:
		raise ToolError(f"{doctype} {name} is cancelled and cannot be submitted.")
	if not doc.has_permission("submit"):
		raise ToolError(f"Your ERPNext role cannot submit {doctype} {name} (Role Permissions or User Permissions).")
	meta = doc.meta
	summary = {f: doc.get(f) for f in _SUMMARY_FIELDS if meta.get_field(f) and doc.get(f) not in (None, "", 0)}
	action_id = _stash_action(ctx, {"op": "submit", "doctype": doctype, "name": name, "values": {}})
	return ToolResult(
		_compact({"status": "awaiting user confirmation", "action": f"submit {doctype} {name}"})
		+ " Tell the user to review and click Confirm to submit.",
		action={
			"id": action_id,
			"kind": "doc",
			"label": f"Submit {doctype} {name}",
			"doctype": doctype,
			"name": name,
			"values": _compact_summary(summary),
		},
	)


def _compact_summary(summary):
	return {k: (str(v) if not isinstance(v, (int, float, str)) else v) for k, v in summary.items()}


# ─────────────────────────────────────────────────────────────────────────────
# Running a confirmed action and reporting what happened
# ─────────────────────────────────────────────────────────────────────────────

_DONE = {
	"create": ("{dt} {name} created.", "{dt} {name} ban gaya hai."),
	"draft": ("{dt} {name} saved as a draft.", "{dt} {name} draft mein save ho gaya hai."),
	"write": ("{dt} {name} updated.", "{dt} {name} update ho gaya hai."),
	"submit": ("{dt} {name} submitted.", "{dt} {name} submit ho gaya hai."),
	"create_submit": ("{dt} {name} created and submitted.", "{dt} {name} ban gaya aur submit ho gaya hai."),
	"write_submit": ("{dt} {name} updated and submitted.", "{dt} {name} update aur submit ho gaya hai."),
}


def done_message(key, lang, **kw):
	en, hi = _DONE[key]
	return ("Ho gaya. " + hi if lang == "hi" else "Done. " + en).format(**kw)


def _error_reason(e, op=None):
	"""A plain reason for an ERPNext error, in English and Hinglish."""
	checks = [
		(frappe.PermissionError, "Your ERPNext role or user permissions do not allow this.", "Aapke ERPNext role/user permission mein yeh allowed nahi hai."),
		(frappe.MandatoryError, "Some required fields are empty.", "Kuch zaroori (mandatory) fields khali hain."),
		(frappe.LinkValidationError, "A linked record (customer, item, account...) does not exist.", "Jo linked record diya (customer, item, account...) woh ERPNext mein nahi mila."),
		(frappe.DuplicateEntryError, "A record with the same name already exists.", "Isi naam ka record pehle se hai."),
		(frappe.UniqueValidationError, "This value must be unique and already exists.", "Yeh value unique honi chahiye, pehle se kisi record mein hai."),
		(frappe.TimestampMismatchError, "Someone changed this document meanwhile. Try again.", "Beech mein kisi ne document badal diya. Dobara try karein."),
		(frappe.DocstatusTransitionError, "The document is already submitted or cancelled.", "Document pehle se submit ya cancel ho chuka hai."),
		(frappe.ValidationError, "ERPNext's validation stopped it. Fix the point above and try again.", "ERPNext ki validation ne roka. Upar wali baat theek karke dobara try karein."),
	]
	for cls, en, hi in checks:
		if isinstance(e, cls):
			return en, hi
	return (
		"Unexpected error; the full details are in Error Log (title: Bee AI Action).",
		"Unexpected error aaya; poori detail Error Log mein hai (title: Bee AI Action).",
	)


def error_text(e):
	"""ERPNext's own message for an error: the messages it showed (frappe.throw / msgprint), else the exception text."""
	msgs = []
	for m in getattr(frappe.local, "message_log", None) or []:
		if isinstance(m, str):
			try:
				m = json.loads(m)
			except Exception:
				m = {"message": m}
		text = m.get("message") if isinstance(m, dict) else str(m)
		if text:
			msgs.append(str(text))
	text = " ".join(msgs[-3:]) or str(e) or e.__class__.__name__
	text = re.sub(r"<br\s*/?>", " ", text)
	text = re.sub(r"<[^>]+>", "", text)
	text = re.sub(r"\s+", " ", html.unescape(text)).strip()
	return text[:500]


def failure_result(e, action=None):
	"""What the user sees when a confirmed action fails: ERPNext's message and a plain reason."""
	action = action or {}
	lang = action.get("lang") or "en"
	message = error_text(e)
	frappe.clear_last_message()
	frappe.local.message_log = []
	en, hi = _error_reason(e, action.get("op"))
	if not isinstance(e, frappe.ValidationError) and not isinstance(e, frappe.PermissionError):
		frappe.log_error(title="Bee AI Action", message=f"{action}\n{frappe.get_traceback()}"[:6000])
	return {
		"ok": 0,
		"doctype": action.get("doctype"),
		"name": action.get("name"),
		"url": f"/app/{frappe.scrub(action['doctype']).replace('_', '-')}/{action['name']}" if action.get("doctype") and action.get("name") else None,
		"message": ("Nahi ho paya." if lang == "hi" else "Not done."),
		"error": message,
		"reason": hi if lang == "hi" else en,
	}


def execute_action(action_id):
	"""Called from the Confirm button. Runs with the user's own permissions (no ignore_permissions).
	Raises on failure; api.confirm_action turns the error into a readable result."""
	action = frappe.cache().get_value(f"bee_ai:action:{action_id}", expires=True)
	if not action or action.get("user") != frappe.session.user:
		frappe.throw("This action has expired. Please ask again.")
	if action.get("kind") and action["kind"] != "doc":
		from bee_ai.engine import features

		result = features.execute(action)
		frappe.cache().delete_value(f"bee_ai:action:{action_id}")
		result.setdefault("ok", 1)
		return result
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	if not access["allowed"]:
		frappe.throw(access.get("reason") or "You are not allowed to use the assistant.", frappe.PermissionError)
	ops = [action["op"]] + (["submit"] if action.get("submit") else [])
	for op in ops:
		reason = acc.write_denied_reason(action["doctype"], op, access, settings)
		if reason:
			frappe.throw(reason, frappe.PermissionError)

	op = action["op"]
	if op == "create":
		doc = frappe.get_doc({"doctype": action["doctype"], **action["values"]})
		if hasattr(doc, "set_missing_values"):
			# Fill what the form would fill on its own (item names, rates, warehouses, taxes).
			try:
				doc.set_missing_values()
			except Exception:
				frappe.clear_last_message()
		doc.insert()
	else:
		doc = frappe.get_doc(action["doctype"], action["name"])
		if op == "submit":
			doc.check_permission("submit")
		else:
			doc.check_permission("write")
			for k, v in action["values"].items():
				if isinstance(v, list):
					doc.set(k, [])
					for row in v:
						doc.append(k, row)
				else:
					doc.set(k, v)
			doc.save()
	if op == "submit" or action.get("submit"):
		if op != "submit":
			doc.check_permission("submit")
		doc.submit()
		key = "submit" if op == "submit" else f"{op}_submit"
	elif op == "create" and doc.meta.is_submittable:
		key = "draft"
	else:
		key = op
	frappe.cache().delete_value(f"bee_ai:action:{action_id}")
	return {
		"ok": 1,
		"doctype": doc.doctype,
		"name": doc.name,
		"url": doc.get_url(),
		"status": {0: "Draft", 1: "Submitted", 2: "Cancelled"}.get(doc.docstatus),
		"message": done_message(key, action.get("lang"), dt=doc.doctype, name=doc.name),
	}


TOOLS = {
	"find_doctype": find_doctype,
	"describe_doctype": describe_doctype,
	"search_records": search_records,
	"list_records": list_records,
	"aggregate": aggregate,
	"get_document": get_document,
	"find_report": find_report,
	"run_report": run_report,
	"prepare_document": prepare_document,
	"prepare_submit": prepare_submit,
}

PROGRESS_LABELS = {
	"find_doctype": "Finding the right data…",
	"describe_doctype": "Checking {doctype}…",
	"search_records": "Looking up {text}…",
	"list_records": "Reading {doctype}…",
	"aggregate": "Calculating from {doctype}…",
	"get_document": "Opening {name}…",
	"find_report": "Finding a report…",
	"run_report": "Running {report_name}…",
	"prepare_document": "Preparing {doctype}…",
	"prepare_submit": "Checking {name}…",
}


def execute(ctx, name, args):
	from bee_ai.engine import features, files

	if name.startswith("zoho_"):
		from bee_ai.connectors.zoho import tools as zoho

		if name in zoho.TOOLS:
			return zoho.execute(ctx, name, args if isinstance(args, dict) else {})
	fn = TOOLS.get(name) or features.TOOLS.get(name) or files.TOOLS.get(name)
	if not fn:
		return ToolResult(f"ERROR: unknown tool {name}")
	if name in ("find_report", "run_report") and not cint(ctx.settings.enable_report_tool):
		return ToolResult("ERROR: reports are disabled")
	if name in ("prepare_document", "prepare_submit") and not ctx.can_write:
		return ToolResult("ERROR: the assistant is read-only for this user")
	if not isinstance(args, dict):
		args = {}
	try:
		return fn(ctx, **args)
	except ToolError as e:
		return ToolResult(f"ERROR: {e}")
	except TypeError as e:
		return ToolResult(f"ERROR: bad arguments for {name}: {e}")
	except frappe.PermissionError:
		frappe.clear_last_message()
		return ToolResult("ERROR: you do not have permission for this data.")
	except Exception as e:
		frappe.clear_last_message()
		frappe.log_error(title="Bee AI Tool", message=f"Bee AI tool {name} failed\nargs: {args}\n{frappe.get_traceback()}"[:4000])
		msg = str(e)
		msg = re.sub(r"\s+", " ", msg)[:240]
		return ToolResult(f"ERROR: query failed: {msg}. Check field names with describe_doctype.")
