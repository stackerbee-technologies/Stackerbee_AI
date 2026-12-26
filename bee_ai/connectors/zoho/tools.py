"""zoho_* tools: read Zoho Books, CRM and Inventory data for the AI model.

Zoho is called as the Zoho user the administrator connected, so Zoho cannot tell Bee AI users apart.
Bee AI Settings decide who may use it: the Zoho column in Access Rules (per role) and the Zoho Module Rules
table (per module, optionally per role). Totals are computed here from the fetched records (or by Zoho CRM's
COQL), never by the model. Read-only: nothing is written to Zoho.
"""

import json
import re
from collections import OrderedDict

import frappe
from frappe.utils import cint, flt, getdate

from bee_ai.connectors.zoho import auth, client
from bee_ai.engine import access as acc

# module -> (API path, key of the list in the response, default columns)
BOOKS_MODULES = OrderedDict(
	invoices=("invoices", "invoices", ["invoice_number", "date", "customer_name", "status", "total", "balance", "due_date"]),
	estimates=("estimates", "estimates", ["estimate_number", "date", "customer_name", "status", "total"]),
	salesorders=("salesorders", "salesorders", ["salesorder_number", "date", "customer_name", "status", "total"]),
	contacts=("contacts", "contacts", ["contact_name", "company_name", "contact_type", "outstanding_receivable_amount", "outstanding_payable_amount"]),
	customerpayments=("customerpayments", "customerpayments", ["payment_number", "date", "customer_name", "payment_mode", "amount"]),
	creditnotes=("creditnotes", "creditnotes", ["creditnote_number", "date", "customer_name", "status", "total", "balance"]),
	purchaseorders=("purchaseorders", "purchaseorders", ["purchaseorder_number", "date", "vendor_name", "status", "total"]),
	bills=("bills", "bills", ["bill_number", "date", "vendor_name", "status", "total", "balance", "due_date"]),
	vendorpayments=("vendorpayments", "vendorpayments", ["payment_number", "date", "vendor_name", "payment_mode", "amount"]),
	expenses=("expenses", "expenses", ["date", "account_name", "vendor_name", "status", "total"]),
	items=("items", "items", ["name", "sku", "rate", "purchase_rate", "status"]),
	projects=("projects", "projects", ["project_name", "customer_name", "status", "billing_type"]),
	journals=("journals", "journals", ["journal_number", "journal_date", "reference_number", "total"]),
	bankaccounts=("bankaccounts", "bankaccounts", ["account_name", "account_type", "balance", "currency_code"]),
	chartofaccounts=("chartofaccounts", "chartofaccounts", ["account_name", "account_type", "account_code"]),
)
INVENTORY_MODULES = OrderedDict(
	items=("items", "items", ["name", "sku", "stock_on_hand", "available_stock", "rate", "purchase_rate", "status"]),
	itemgroups=("itemgroups", "itemgroups", ["group_name", "status"]),
	compositeitems=("compositeitems", "composite_items", ["name", "sku", "stock_on_hand", "rate"]),
	salesorders=("salesorders", "salesorders", ["salesorder_number", "date", "customer_name", "status", "total"]),
	invoices=("invoices", "invoices", ["invoice_number", "date", "customer_name", "status", "total", "balance"]),
	packages=("packages", "packages", ["package_number", "date", "customer_name", "status"]),
	shipmentorders=("shipmentorders", "shipmentorders", ["shipment_number", "date", "customer_name", "status", "carrier"]),
	salesreturns=("salesreturns", "salesreturns", ["salesreturn_number", "date", "customer_name", "status"]),
	creditnotes=("creditnotes", "creditnotes", ["creditnote_number", "date", "customer_name", "status", "total"]),
	customerpayments=("customerpayments", "customerpayments", ["payment_number", "date", "customer_name", "amount"]),
	purchaseorders=("purchaseorders", "purchaseorders", ["purchaseorder_number", "date", "vendor_name", "status", "total"]),
	purchasereceives=("purchasereceives", "purchasereceives", ["purchasereceive_number", "date", "vendor_name", "status"]),
	bills=("bills", "bills", ["bill_number", "date", "vendor_name", "status", "total", "balance"]),
	contacts=("contacts", "contacts", ["contact_name", "company_name", "contact_type", "outstanding_receivable_amount"]),
	inventoryadjustments=("inventoryadjustments", "inventory_adjustments", ["reference_number", "date", "reason", "adjustment_type", "status"]),
	transferorders=("transferorders", "transfer_orders", ["transfer_order_number", "date", "from_warehouse_name", "to_warehouse_name", "status"]),
	warehouses=("settings/warehouses", "warehouses", ["warehouse_name", "status", "city"]),
)
# CRM modules are API names; custom modules work too. These get sensible default columns.
CRM_MODULES = OrderedDict(
	Leads=["First_Name", "Last_Name", "Company", "Lead_Status", "Lead_Source", "Email", "Created_Time"],
	Contacts=["First_Name", "Last_Name", "Account_Name", "Email", "Phone", "Created_Time"],
	Accounts=["Account_Name", "Industry", "Phone", "Billing_City", "Created_Time"],
	Deals=["Deal_Name", "Account_Name", "Stage", "Amount", "Closing_Date", "Owner"],
	Tasks=["Subject", "Status", "Priority", "Due_Date", "Owner"],
	Calls=["Subject", "Call_Type", "Call_Start_Time", "Call_Duration", "Owner"],
	Meetings=["Event_Title", "Start_DateTime", "End_DateTime", "Owner"],
	Products=["Product_Name", "Product_Code", "Unit_Price", "Qty_in_Stock"],
	Quotes=["Subject", "Account_Name", "Quote_Stage", "Grand_Total", "Valid_Till"],
	Sales_Orders=["Subject", "Account_Name", "Status", "Grand_Total", "Due_Date"],
	Purchase_Orders=["Subject", "Vendor_Name", "Status", "Grand_Total", "PO_Date"],
	Invoices=["Subject", "Account_Name", "Status", "Grand_Total", "Invoice_Date"],
	Vendors=["Vendor_Name", "Email", "Phone", "City"],
	Campaigns=["Campaign_Name", "Type", "Status", "Start_Date", "End_Date"],
	Cases=["Subject", "Status", "Priority", "Case_Origin", "Created_Time"],
)
CATALOG = {"books": BOOKS_MODULES, "inventory": INVENTORY_MODULES, "crm": CRM_MODULES}
# Hints for Books/Inventory list params (Zoho filters there are per module, not generic).
PARAM_HINT = (
	'Books/Inventory params, e.g. {"status":"unpaid|overdue|paid|draft|sent|void|partially_paid","date_start":"2026-10-01",'
	'"date_end":"2026-10-31","customer_name":"X","contact_type":"customer|vendor","sort_column":"date","sort_order":"D"}. '
)
AGG_FUNCS = {"count", "sum", "avg", "min", "max"}
PERIODS = {"day", "week", "month", "quarter", "year"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
SAFE_FIELD = re.compile(r"^[A-Za-z0-9_.$]+$")
SKIP_KEYS = {"custom_fields", "custom_field_hash", "tags", "documents", "template_id", "zcrm_potential_id"}


class ZohoToolError(Exception):
	pass


# ─────────────────────────────────────────────────────────────────────────────
# Who may use what (all from Bee AI Settings)
# ─────────────────────────────────────────────────────────────────────────────


def products_for(ctx):
	settings = ctx.settings
	if not ctx.access.get("can_zoho") or not auth.is_connected(settings):
		return []
	return auth.enabled_products(settings)


def _rules(settings):
	return {(r.product.lower().replace("zoho ", ""), (r.module or "").strip().lower()): r for r in (settings.get("zoho_rules") or []) if r.product and r.module}


def _is_admin(user):
	return user == "Administrator" or "System Manager" in frappe.get_roles(user)


def can_read_module(ctx, product, module):
	settings = ctx.settings
	rule = _rules(settings).get((product, module.lower()))
	if rule is not None:
		if not cint(rule.allow_read):
			return False
		roles = [r.strip() for r in (rule.only_roles or "").split(",") if r.strip()]
		return not roles or _is_admin(ctx.user) or bool(set(roles) & set(frappe.get_roles(ctx.user)))
	if (settings.get("zoho_module_mode") or "").startswith("Only"):
		return False
	if product == "crm":
		return True
	return module in CATALOG[product]


def allowed_modules(ctx, product):
	settings = ctx.settings
	names = list(CATALOG[product])
	for (p, m), r in _rules(settings).items():
		if p == product and cint(r.allow_read):
			real = next((n for n in names if n.lower() == m), r.module.strip())
			if real not in names:
				names.append(real)
	return [m for m in names if can_read_module(ctx, product, m)]


def _resolve(ctx, product, module):
	product = (product or "").strip().lower().replace("zoho", "").strip() or None
	products = products_for(ctx)
	if not products:
		raise ZohoToolError("Zoho is not available for this user.")
	if product not in products:
		if product is None and len(products) == 1:
			product = products[0]
		else:
			raise ZohoToolError(f"product must be one of: {', '.join(products)}")
	module = str(module or "").strip()
	if not module:
		raise ZohoToolError("module is required")
	catalog = CATALOG[product]
	norm = lambda x: re.sub(r"[\s_-]", "", x.lower())
	match = next((m for m in catalog if norm(m) in (norm(module), norm(module) + "s")), None)
	if product == "crm":
		module = match or module.replace(" ", "_")
		if not SAFE_FIELD.match(module):
			raise ZohoToolError("bad module name")
	else:
		if not match:
			raise ZohoToolError(f"Unknown {client.PRODUCT_LABELS[product]} module. Use one of: {', '.join(allowed_modules(ctx, product))}")
		module = match
	if not can_read_module(ctx, product, module):
		raise ZohoToolError(f"{module} in {client.PRODUCT_LABELS[product]} is not enabled for Bee AI. An administrator can allow it in Bee AI Settings > Zoho.")
	return product, module


# ─────────────────────────────────────────────────────────────────────────────
# Schemas
# ─────────────────────────────────────────────────────────────────────────────


def tool_schemas(ctx):
	from bee_ai.engine.tools import _FILTERS_SCHEMA, _fn

	products = products_for(ctx)
	if not products:
		return []
	mods = "; ".join(f"{p}: {', '.join(allowed_modules(ctx, p)[:18])}" for p in products)
	prod = {"type": "string", "enum": products}
	filters = dict(_FILTERS_SCHEMA, description="List of [field, operator, value] on Zoho field names (from zoho_describe). Dates YYYY-MM-DD.")
	params = {"type": "object", "description": PARAM_HINT + "Use when they narrow the data; filters still apply."}
	return [
		_fn(
			"zoho_describe",
			f"Zoho field names and sample values of a module. Modules: {mods}.",
			{"product": prod, "module": {"type": "string"}},
			["product", "module"],
		),
		_fn(
			"zoho_list",
			"List Zoho records (shown to the user as a table). Use search to find a customer/deal/invoice the user named.",
			{
				"product": prod,
				"module": {"type": "string"},
				"fields": {"type": "array", "items": {"type": "string"}},
				"filters": filters,
				"params": params,
				"search": {"type": "string"},
				"order_by": {"type": "string", "description": "e.g. 'total desc'"},
				"limit": {"type": "integer"},
			},
			["product", "module"],
		),
		_fn(
			"zoho_aggregate",
			"Count/sum/avg/min/max of Zoho records with optional grouping or time periods. Use for any Zoho total, count, top-N or trend.",
			{
				"product": prod,
				"module": {"type": "string"},
				"metrics": {"type": "array", "items": {"type": "object"}, "description": 'e.g. [{"fn":"sum","field":"total"},{"fn":"count"}]'},
				"group_by": {"type": "array", "items": {"type": "string"}, "description": "Up to 2 fields"},
				"period": {"type": "object", "description": '{"field":"date","unit":"day|week|month|quarter|year"}'},
				"filters": filters,
				"params": params,
				"order_by": {"type": "string"},
				"limit": {"type": "integer"},
			},
			["product", "module", "metrics"],
		),
		_fn(
			"zoho_get",
			"Read one Zoho record in full (with line items). id is the Zoho record id (e.g. invoice_id) from zoho_list.",
			{"product": prod, "module": {"type": "string"}, "id": {"type": "string"}},
			["product", "module", "id"],
		),
	]


def prompt_lines(ctx, offered=None):
	products = products_for(ctx)
	if not products or (offered is not None and not any(t.startswith("zoho_") for t in offered)):
		return []
	names = ", ".join(client.PRODUCT_LABELS[p] for p in products)
	usage = ctx.settings.get("zoho_usage") or "AI decides"
	lines = [f"- Zoho is connected ({names}). Use the zoho_* tools for Zoho data; zoho_describe first if unsure of field names. Never mix Zoho and ERPNext numbers in one total."]
	if usage.startswith("Zoho first"):
		lines.append("- Zoho is the main data source: answer business questions from Zoho unless the user asks for ERPNext.")
	elif usage.startswith("Only when"):
		lines.append("- Use Zoho only when the user mentions Zoho, Books, CRM or Inventory by name; otherwise use ERPNext.")
	else:
		lines.append("- If the user says Zoho (or the data lives only in Zoho, e.g. CRM deals), use Zoho; otherwise ERPNext.")
	return lines


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _flat(v):
	"""CRM lookups come as {"name": .., "id": ..}; lists of those as lists."""
	if isinstance(v, dict):
		return v.get("name") or v.get("display_value") or v.get("id")
	if isinstance(v, list):
		return ", ".join(str(_flat(x)) for x in v if x not in (None, ""))[:200] or None
	return v


def _clean_row(row):
	return {k: _flat(v) for k, v in row.items() if not k.startswith("$") and k not in SKIP_KEYS}


def _num(v):
	if isinstance(v, bool):
		return None
	if isinstance(v, (int, float)):
		return v
	if isinstance(v, str):
		s = v.replace(",", "").strip()
		if re.fullmatch(r"-?\d+(\.\d+)?", s):
			return float(s)
	return None


def _get(row, field):
	if field in row:
		return _flat(row[field])
	low = field.lower()
	for k, v in row.items():
		if k.lower() == low:
			return _flat(v)
	return None


def _cmp_pair(a, b):
	"""Make two values comparable: numbers as numbers, a date against a date-time on its date part."""
	na, nb = _num(a), _num(b)
	if na is not None and nb is not None:
		return na, nb
	a, b = "" if a is None else str(a), "" if b is None else str(b)
	if DATE_RE.match(a) and DATE_RE.match(b) and (len(a) == 10 or len(b) == 10):
		return a[:10], b[:10]
	return a.lower(), b.lower()


def _match(row, filters):
	for f in filters:
		field, op, value = f
		v = _get(row, field)
		if op == "is":
			is_set = v not in (None, "")
			if (str(value).lower() == "set") != is_set:
				return False
			continue
		if op in ("like", "not like"):
			pat = re.escape(str(value).lower()).replace("%", ".*").replace("_", ".")
			hit = re.fullmatch(pat if "%" in str(value) else f".*{pat}.*", str(v or "").lower(), re.S) is not None
			if hit != (op == "like"):
				return False
			continue
		if op in ("in", "not in"):
			vals = value if isinstance(value, (list, tuple)) else [x.strip() for x in str(value).split(",")]
			hit = any(_cmp_pair(v, x)[0] == _cmp_pair(v, x)[1] for x in vals)
			if hit != (op == "in"):
				return False
			continue
		if op == "between":
			lo, hi = (list(value) + [None, None])[:2] if isinstance(value, (list, tuple)) else (None, None)
			if v in (None, ""):
				return False
			a, b = _cmp_pair(v, lo)
			c, d = _cmp_pair(v, hi)
			if not (a >= b and c <= d):
				return False
			continue
		a, b = _cmp_pair(v, value)
		if v in (None, "") and op not in ("!=",):
			return False
		ok = {"=": a == b, "!=": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}.get(op)
		if not ok:
			return False
	return True


OPS = {"=": "=", "==": "=", "!=": "!=", "<>": "!=", ">": ">", "<": "<", ">=": ">=", "<=": "<=", "like": "like",
	"not like": "not like", "contains": "like", "in": "in", "not in": "not in", "between": "between", "is": "is"}


def _parse_filters(filters):
	if isinstance(filters, str):
		try:
			filters = json.loads(filters)
		except ValueError:
			raise ZohoToolError("filters must be a list of [field, operator, value]")
	if isinstance(filters, dict):
		filters = [[k, "=", v] for k, v in filters.items()]
	out = []
	for f in filters or []:
		if not isinstance(f, (list, tuple)) or len(f) < 2:
			raise ZohoToolError("each filter is [field, operator, value]")
		if len(f) == 2:
			f = [f[0], "=", f[1]]
		field, op, value = str(f[0]).split(".")[-1], str(f[1]).lower().strip(), f[2]
		if op not in OPS:
			raise ZohoToolError(f"unknown operator {op}")
		if not SAFE_FIELD.match(field):
			raise ZohoToolError(f"bad field name {field}")
		op = OPS[op]
		if op == "like" and "%" not in str(value):
			value = f"%{value}%"
		out.append([field, op, value])
	return out


def _clean_params(params):
	if isinstance(params, str):
		try:
			params = json.loads(params)
		except ValueError:
			params = {}
	if not isinstance(params, dict):
		return {}
	blocked = {"organization_id", "page", "per_page", "authtoken"}
	return {str(k): (",".join(map(str, v)) if isinstance(v, list) else v) for k, v in params.items() if str(k) not in blocked and v not in (None, "")}


def _label(key):
	return key.replace("_", " ").strip().title().replace("Id", "ID")


def _ftype(rows, key):
	for r in rows[:20]:
		v = r.get(key)
		if v in (None, ""):
			continue
		if isinstance(v, bool):
			return "Data"
		if isinstance(v, (int, float)):
			return "Float"
		if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
			return "Date"
		return "Data"
	return "Data"


def _columns(rows, keys):
	return [{"key": k, "label": _label(k), "fieldtype": _ftype(rows, k)} for k in keys]


def _default_keys(product, module, rows):
	if product == "crm":
		wanted = CRM_MODULES.get(module) or []
	else:
		wanted = CATALOG[product][module][2]
	keys = [k for k in wanted if any(k in r for r in rows[:20])]
	if not keys and rows:
		keys = [k for k, v in rows[0].items() if not k.endswith("_id") and not isinstance(v, (dict, list))][:7]
	return keys


def _sort(rows, order_by, default_key=None, default_desc=True):
	key, desc = default_key, default_desc
	if order_by:
		parts = str(order_by).split()
		key = parts[0]
		desc = len(parts) > 1 and parts[1].lower().startswith("d")
	if not key:
		return rows

	def k(r):
		v = r.get(key)
		n = _num(v)
		return (0, n, "") if n is not None else (1 if v in (None, "") else 0, 0, str(v or "").lower())

	present = [r for r in rows if r.get(key) not in (None, "")]
	missing = [r for r in rows if r.get(key) in (None, "")]
	return sorted(present, key=k, reverse=desc) + missing


def _compact(obj):
	return json.dumps(obj, default=str, separators=(",", ":"), ensure_ascii=False)


def _max_records(ctx):
	return cint(ctx.settings.get("zoho_max_records")) or 2000


def _result(ctx, product, module, rows, more, title=None, chart=None, columns=None, extra=None):
	from bee_ai.engine.tools import ToolResult

	result = {"row_count": len(rows)}
	if more:
		result["note"] = f"Zoho has more records than the {_max_records(ctx)} read; results cover only those. Narrow with filters/params or a date range."
	if extra:
		result.update(extra)
	result["rows"] = rows[: ctx.max_rows_ai]
	if len(rows) > ctx.max_rows_ai:
		result["shown_to_you"] = f"first {ctx.max_rows_ai}; the user sees all {len(rows)} in the table"
	display = None
	if rows:
		display = {
			"type": "table",
			"title": title or f"{client.PRODUCT_LABELS[product]}: {_label(module)}",
			"columns": columns or _columns(rows, list(rows[0].keys())),
			"rows": rows,
			"chart": chart,
		}
	return ToolResult(_compact(result), display=display)


# ─────────────────────────────────────────────────────────────────────────────
# Fetching
# ─────────────────────────────────────────────────────────────────────────────


def _crm_fields_param(fields):
	fields = [f for f in fields if SAFE_FIELD.match(f) and f != "id"]
	return ",".join(dict.fromkeys(["id"] + fields))


def _crm_where(filters):
	"""COQL WHERE clause, or None when a filter cannot be expressed safely (then filtering happens here)."""
	parts = []
	for field, op, value in filters:
		if field.endswith("_Time") or field.endswith("DateTime"):
			return None  # date-time fields need a time zone in COQL; filter those here instead

		def lit(v):
			if isinstance(v, bool):
				return "true" if v else "false"
			if isinstance(v, (int, float)):
				return str(v)
			return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"

		if op == "is":
			parts.append(f"{field} is {'not null' if str(value).lower() == 'set' else 'null'}")
		elif op in ("in", "not in"):
			vals = value if isinstance(value, (list, tuple)) else [x.strip() for x in str(value).split(",")]
			if not vals:
				return None
			parts.append(f"{field} {op} ({', '.join(lit(v) for v in vals)})")
		elif op == "between":
			if not isinstance(value, (list, tuple)) or len(value) != 2:
				return None
			parts.append(f"{field} between {lit(value[0])} and {lit(value[1])}")
		elif op == "not like":
			parts.append(f"not {field} like {lit(value)}")
		else:
			parts.append(f"{field} {op} {lit(value)}")
	return " and ".join(parts) if parts else "id is not null"


def _fetch(ctx, product, module, fields=None, filters=None, params=None, search=None):
	"""Records matching filters. Returns (rows, more_left). Tries server-side filtering first where Zoho supports it."""
	max_records = _max_records(ctx)
	if product == "crm":
		fields = list(fields or CRM_MODULES.get(module) or [])
		filter_fields = [f[0] for f in filters]
		if search:
			data = client.request("crm", f"{module}/search", {"word": search, "per_page": 200, "fields": _crm_fields_param(fields + filter_fields)})
			rows = data.get("data") or []
			return [r for r in map(_clean_row, rows) if _match(r, filters)], client.has_more("crm", data)
		where = _crm_where(filters) if filters else None
		if where and fields:
			select = ", ".join(dict.fromkeys(["id"] + [f for f in fields + filter_fields if SAFE_FIELD.match(f)]))
			try:
				rows, more = client.coql(f"select {select} from {module} where {where} limit {min(max_records, 2000)}")
				return [_clean_row(r) for r in rows], more
			except client.ZohoError:
				pass  # fall back to reading pages and filtering here
		if not fields:
			fields = [f["api_name"] for f in _crm_field_meta(module)[:8]]
		rows, more = client.fetch("crm", module, "data", {"fields": _crm_fields_param(fields + filter_fields)}, max_records)
		return [r for r in map(_clean_row, rows) if _match(r, filters)], more

	path, list_key, _cols = CATALOG[product][module]
	p = _clean_params(params)
	if search:
		p["search_text"] = search
	rows, more = client.fetch(product, path, list_key, p, max_records)
	return [r for r in map(_clean_row, rows) if _match(r, filters)], more


def _crm_field_meta(module):
	data = client.request("crm", "settings/fields", {"module": module})
	return [f for f in data.get("fields") or [] if f.get("api_name")]


# ─────────────────────────────────────────────────────────────────────────────
# Tools
# ─────────────────────────────────────────────────────────────────────────────


def zoho_describe(ctx, product=None, module=None):
	from bee_ai.engine.tools import ToolResult

	product, module = _resolve(ctx, product, module)
	if product == "crm":
		out = []
		for f in _crm_field_meta(module)[:80]:
			item = {"field": f["api_name"], "label": f.get("field_label"), "type": f.get("data_type")}
			opts = [o.get("actual_value") or o.get("display_value") for o in f.get("pick_list_values") or []]
			if opts:
				item["options"] = [o for o in opts if o][:15]
			out.append(item)
		return ToolResult(_compact({"module": module, "fields": out}))
	path, list_key, cols = CATALOG[product][module]
	rows, _more = client.fetch(product, path, list_key, {}, 3)
	sample = {}
	for r in rows:
		for k, v in _clean_row(r).items():
			if k not in sample and v not in (None, "") and not isinstance(v, (dict, list)):
				sample[k] = str(v)[:40]
	if not rows:
		return ToolResult(_compact({"module": module, "note": "No records yet.", "usual_fields": cols}))
	return ToolResult(_compact({"module": module, "fields_with_sample_values": sample, "params_hint": PARAM_HINT}))


def zoho_list(ctx, product=None, module=None, fields=None, filters=None, params=None, search=None, order_by=None, limit=None):
	product, module = _resolve(ctx, product, module)
	if isinstance(fields, str):
		fields = [f.strip() for f in fields.split(",") if f.strip()]
	fields = [str(f).split(".")[-1] for f in (fields or []) if SAFE_FIELD.match(str(f).split(".")[-1])][:12]
	flt_list = _parse_filters(filters)
	rows, more = _fetch(ctx, product, module, fields, flt_list, params, search)
	total = len(rows)
	rows = _sort(rows, order_by)
	limit = min(cint(limit) or 20, ctx.max_rows_display)
	rows = rows[:limit]
	keys = fields or _default_keys(product, module, rows)
	id_key = _id_key(product, module, rows[0]) if rows else None
	shown = [{k: r.get(k) for k in keys} for r in rows]
	extra = {"total_matching": total} if total > len(rows) else {}
	ai_rows = [dict(r, **({id_key: src.get(id_key)} if id_key else {})) for r, src in zip(shown, rows)]
	res = _result(ctx, product, module, shown, more, columns=_columns(shown, keys), extra=extra)
	data = json.loads(res.text)
	data["rows"] = ai_rows[: ctx.max_rows_ai]
	res.text = _compact(data)
	return res


def _id_key(product, module, row):
	"""The record id field of a list row (zoho_get needs it): invoice_id, salesorder_id, payment_id..."""
	if product == "crm":
		return "id"
	singular = module[:-1] if module.endswith("s") else module
	for k in (f"{singular}_id", singular.replace("orders", "_orders") + "_id", "payment_id", "account_id", "group_id"):
		if k in row:
			return k
	return next((k for k in row if k.endswith("_id")), None)


def zoho_get(ctx, product=None, module=None, id=None):
	from bee_ai.engine.tools import ToolResult

	product, module = _resolve(ctx, product, module)
	rid = str(id or "").strip()
	if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", rid):
		raise ZohoToolError("id must be the Zoho record id from zoho_list")
	if product == "crm":
		data = client.request("crm", f"{module}/{rid}")
		rec = (data.get("data") or [{}])[0]
	else:
		path = CATALOG[product][module][0]
		data = client.request(product, f"{path}/{rid}")
		rec = next((v for k, v in data.items() if isinstance(v, dict) and k not in ("page_context",)), {})
	if not rec:
		return ToolResult("Not found.")
	rec = {k: v for k, v in rec.items() if not k.startswith("$") and k not in SKIP_KEYS and v not in (None, "", [], {})}
	items = rec.get("line_items") or rec.get("Product_Details") or rec.get("Ordered_Items") or rec.get("Invoiced_Items")
	display = None
	if isinstance(items, list) and items:
		rows = [_clean_row(i) for i in items if isinstance(i, dict)]
		keys = [k for k in ("name", "item_name", "product", "sku", "description", "quantity", "rate", "item_total", "list_price", "total") if any(k in r for r in rows)][:7]
		if keys:
			rows = [{k: r.get(k) for k in keys} for r in rows]
			display = {"type": "table", "title": "Items", "columns": _columns(rows, keys), "rows": rows}
	text = _compact({k: _flat(v) if not isinstance(v, list) else [(_clean_row(x) if isinstance(x, dict) else x) for x in v[:30]] for k, v in rec.items()})
	return ToolResult(text[:7000], display=display)


def _period_key(value, unit):
	d = getdate(str(value)[:10])
	if unit == "day":
		return d.isoformat(), d.strftime("%d %b %Y")
	if unit == "week":
		y, w, _ = d.isocalendar()
		return f"{y}-W{w:02d}", f"Week {w} {y}"
	if unit == "month":
		return d.strftime("%Y-%m"), d.strftime("%b %Y")
	if unit == "quarter":
		q = (d.month - 1) // 3 + 1
		return f"{d.year}-Q{q}", f"Q{q} {d.year}"
	return str(d.year), str(d.year)


def _metric_label(fn, field):
	if fn == "count" and not field:
		return "Count"
	name = _label(field)
	if fn == "sum" and name.lower().startswith("total"):
		return name
	return {"sum": "Total {0}", "avg": "Average {0}", "min": "Lowest {0}", "max": "Highest {0}", "count": "Number of {0}"}[fn].format(name)


def zoho_aggregate(ctx, product=None, module=None, metrics=None, group_by=None, period=None, filters=None, params=None, order_by=None, limit=None):
	product, module = _resolve(ctx, product, module)
	if isinstance(metrics, dict):
		metrics = [metrics]
	metrics = [m for m in (metrics or [{"fn": "count"}]) if isinstance(m, dict)] or [{"fn": "count"}]
	specs = []
	for m in metrics[:4]:
		fn = str(m.get("fn") or "count").lower()
		field = str(m.get("field") or "").split(".")[-1]
		if fn not in AGG_FUNCS:
			raise ZohoToolError(f"fn must be one of {', '.join(sorted(AGG_FUNCS))}")
		if fn != "count" and not field:
			raise ZohoToolError(f"{fn} needs a field")
		if field and not SAFE_FIELD.match(field):
			raise ZohoToolError(f"bad field name {field}")
		alias = f"{fn}_{field}" if field else "count"
		specs.append((fn, field, alias))
	if isinstance(group_by, str):
		group_by = [group_by]
	group_by = [str(g).split(".")[-1] for g in (group_by or []) if SAFE_FIELD.match(str(g).split(".")[-1])][:2]
	unit = field_p = None
	if isinstance(period, dict) and period.get("field"):
		unit = str(period.get("unit") or "month").lower()
		field_p = str(period["field"]).split(".")[-1]
		if unit not in PERIODS or not SAFE_FIELD.match(field_p):
			raise ZohoToolError("period is {field, unit: day|week|month|quarter|year}")
	flt_list = _parse_filters(filters)

	needed = list(dict.fromkeys(group_by + ([field_p] if field_p else []) + [f for _fn, f, _a in specs if f]))
	rows, more = None, False
	if product == "crm" and not field_p:
		rows = _crm_coql_aggregate(ctx, module, specs, group_by, flt_list)
	if rows is None:
		raw, more = _fetch(ctx, product, module, needed or None, flt_list, params)
		rows = _aggregate_rows(raw, specs, group_by, unit, field_p)
	if not rows:
		from bee_ai.engine.tools import ToolResult

		return ToolResult(_compact({"rows": [], "row_count": 0, "note": "No matching records."}))

	if field_p and not group_by:
		rows = sorted(rows, key=lambda r: r.pop("_pkey", ""))
	else:
		for r in rows:
			r.pop("_pkey", None)
		rows = _sort(rows, order_by, specs[0][2] if (group_by or field_p) else None, True)
	limit = min(cint(limit) or 60, ctx.max_rows_display)
	rows = rows[:limit]

	keys = group_by + (["period"] if field_p else []) + [a for _f, _fl, a in specs]
	columns = []
	for k in keys:
		spec = next((s for s in specs if s[2] == k), None)
		if spec:
			columns.append({"key": k, "label": _metric_label(spec[0], spec[1]), "fieldtype": "Int" if spec[0] == "count" else "Float"})
		else:
			columns.append({"key": k, "label": "Period" if k == "period" else _label(k), "fieldtype": "Data"})
	rows = [{k: r.get(k) for k in keys} for r in rows]
	metric_keys = [s[2] for s in specs]
	labels = [k for k in keys if k not in metric_keys]
	chart = {"label_keys": labels, "value_keys": metric_keys} if labels else None
	title = " & ".join(c["label"] for c in columns if c["key"] in metric_keys[:2])
	title += f" by {' & '.join(c['label'] for c in columns if c['key'] in labels)}" if labels else ""
	return _result(ctx, product, module, rows, more, title=f"{client.PRODUCT_LABELS[product]}: {title}", chart=chart, columns=columns)


def _aggregate_rows(raw, specs, group_by, unit, field_p):
	groups = OrderedDict()
	for r in raw:
		key_vals = [_get(r, g) for g in group_by]
		pkey = plabel = None
		if field_p:
			pv = _get(r, field_p)
			if not pv or not DATE_RE.match(str(pv)):
				continue
			pkey, plabel = _period_key(pv, unit)
		key = tuple(key_vals) + ((pkey,) if field_p else ())
		g = groups.get(key)
		if g is None:
			g = groups[key] = {"_vals": key_vals, "_pkey": pkey, "_plabel": plabel, "_acc": [[] for _ in specs]}
		for i, (fn, field, _alias) in enumerate(specs):
			if fn == "count":
				if not field or _get(r, field) not in (None, ""):
					g["_acc"][i].append(1)
			else:
				n = _num(_get(r, field))
				if n is not None:
					g["_acc"][i].append(n)
	out = []
	for g in groups.values():
		row = {k: v for k, v in zip(group_by, g["_vals"])}
		if field_p:
			row["period"] = g["_plabel"]
			row["_pkey"] = g["_pkey"]
		for (fn, _field, alias), vals in zip(specs, g["_acc"]):
			if fn == "count":
				row[alias] = len(vals)
			elif not vals:
				row[alias] = None
			elif fn == "sum":
				row[alias] = flt(sum(vals), 2)
			elif fn == "avg":
				row[alias] = flt(sum(vals) / len(vals), 2)
			elif fn == "min":
				row[alias] = min(vals)
			else:
				row[alias] = max(vals)
		out.append(row)
	return out


def _crm_coql_aggregate(ctx, module, specs, group_by, filters):
	"""Totals computed by Zoho CRM itself (no record limit). None when COQL cannot do it; then we count here."""
	where = _crm_where(filters)
	if where is None:
		return None
	exprs = []
	for fn, field, _alias in specs:
		exprs.append(f"{fn.upper()}({field or 'id'})")
	select = ", ".join(group_by + exprs)
	query = f"select {select} from {module} where {where}"
	if group_by:
		query += f" group by {', '.join(group_by)}"
	query += " limit 2000"
	try:
		rows, more = client.coql(query)
	except client.ZohoError:
		return None
	if more:
		return None
	out = []
	for r in rows:
		r = _clean_row(r)
		row = {g: _get(r, g) for g in group_by}
		for (fn, field, alias), expr in zip(specs, exprs):
			v = r.get(expr)
			if v is None:
				v = next((val for k, val in r.items() if k.lower() == expr.lower()), None)
			n = _num(v)
			row[alias] = int(n) if fn == "count" and n is not None else (flt(n, 2) if n is not None else None)
		out.append(row)
	return out


TOOLS = {
	"zoho_describe": zoho_describe,
	"zoho_list": zoho_list,
	"zoho_aggregate": zoho_aggregate,
	"zoho_get": zoho_get,
}

PROGRESS_LABELS = {
	"zoho_describe": "Checking Zoho {module}…",
	"zoho_list": "Reading Zoho {module}…",
	"zoho_aggregate": "Calculating from Zoho {module}…",
	"zoho_get": "Opening Zoho record…",
}


def execute(ctx, name, args):
	"""Run one zoho_* tool. Errors come back as text so the model can fix its call."""
	from bee_ai.engine.tools import ToolResult

	if not products_for(ctx):
		return ToolResult("ERROR: Zoho is not available for this user.")
	try:
		return TOOLS[name](ctx, **args)
	except ZohoToolError as e:
		return ToolResult(f"ERROR: {e}")
	except client.ZohoError as e:
		return ToolResult(f"ERROR: {e}")
	except TypeError as e:
		return ToolResult(f"ERROR: bad arguments for {name}: {e}")
	except Exception:
		frappe.clear_last_message()
		frappe.log_error(title="Bee AI Zoho", message=f"Bee AI tool {name} failed\nargs: {args}\n{frappe.get_traceback()}"[:4000])
		return ToolResult("ERROR: the Zoho request failed. Try a simpler question, or check Bee AI Settings > Zoho > Test Zoho.")
