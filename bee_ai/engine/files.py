"""Files a user attaches in chat. Excel/CSV are read as a table, PDF/TXT as text.
The AI gets a short summary of the file; for totals it calls file_query, so numbers come from the file, not a guess.
Rows can be imported (new records, or updates to existing ones, optionally submitted) with prepare_import,
only after the user clicks Confirm."""

import datetime
import io
import re

import frappe
from frappe.utils import cint, flt, getdate

from bee_ai.engine import access as acc
from bee_ai.engine.tools import ToolError, ToolResult, _compact, _resolve_doctype

EXTENSIONS = {"xlsx", "xls", "csv", "pdf", "txt"}
MAX_ROWS = 20000
TEXT_TO_AI = 6000  # characters of a PDF/text file sent with each question (about 1,500 tokens)
SAMPLE_ROWS = 5
CACHE_SECONDS = 3600
OPS = {"=", "!=", ">", "<", ">=", "<=", "like", "not like", "in", "not in", "is"}
AGG = {"count", "sum", "avg", "min", "max"}


# ─────────────────────────────────────────────────────────────────────────────
# Upload and reading
# ─────────────────────────────────────────────────────────────────────────────


def save_upload(filename, content, settings):
	ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
	if ext not in EXTENSIONS:
		frappe.throw(frappe._("Please attach an Excel, CSV, PDF or text file."))
	limit_mb = cint(settings.get("max_upload_mb")) or 5
	if len(content) > limit_mb * 1024 * 1024:
		frappe.throw(frappe._("This file is larger than {0} MB.").format(limit_mb))
	doc = frappe.get_doc(
		{"doctype": "File", "file_name": filename, "content": content, "is_private": 1, "folder": "Home/Attachments"}
	).insert()
	try:
		info = load(doc.name)
	except ToolError as e:
		doc.delete(ignore_permissions=True)
		frappe.throw(str(e))
	return {"file": doc.name, **summary(info)}


def summary(info):
	out = {"file_name": info["file_name"], "kind": info["kind"]}
	if info["kind"] == "table":
		out.update(rows=len(info["rows"]), columns=info["columns"][:40], sheet=info.get("sheet"))
	else:
		out.update(pages=info.get("pages"), chars=len(info["text"]))
	return out


def load(file_name):
	"""Read an attached file once and keep the result for an hour. Only the uploader (or an admin) may read it."""
	if not file_name or not frappe.db.exists("File", file_name):
		raise ToolError("The attached file was not found. Please attach it again.")
	owner, fname, modified = frappe.db.get_value("File", file_name, ["owner", "file_name", "modified"])
	if owner != frappe.session.user and "System Manager" not in frappe.get_roles():
		raise ToolError("You can only use files you attached yourself.")
	key = f"bee_ai:file:{file_name}:{modified}"
	cached = frappe.cache().get_value(key)
	if cached:
		return cached
	content = frappe.get_doc("File", file_name).get_content()
	if isinstance(content, str):
		content = content.encode()
	ext = (fname.rsplit(".", 1)[-1] if "." in fname else "").lower()
	if ext in ("xlsx", "xls", "csv"):
		sheet, header, rows = _read_table(ext, content)
		if not header:
			raise ToolError("The file has no data.")
		info = {"kind": "table", "file_name": fname, "sheet": sheet, "columns": header, "rows": rows}
		info["types"] = _column_types(info)
	elif ext == "pdf":
		text, pages = _read_pdf(content)
		info = {"kind": "text", "file_name": fname, "text": text, "pages": pages}
	else:
		info = {"kind": "text", "file_name": fname, "text": content.decode("utf-8", "ignore"), "pages": None}
	frappe.cache().set_value(key, info, expires_in_sec=CACHE_SECONDS)
	return info


def _cell(v):
	if isinstance(v, datetime.datetime):
		return v.date().isoformat() if not (v.hour or v.minute or v.second) else v.isoformat(sep=" ", timespec="minutes")
	if isinstance(v, datetime.date):
		return v.isoformat()
	if isinstance(v, float) and v.is_integer():
		return int(v)
	if isinstance(v, str):
		v = v.strip()
		return v or None
	return v


def _read_table(ext, content):
	sheet = None
	if ext == "xlsx":
		from openpyxl import load_workbook

		try:
			wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
		except Exception:
			raise ToolError("Could not open this Excel file. Save it as .xlsx or .csv and try again.")
		# First sheet that has data.
		ws = next((s for s in wb.worksheets if s.max_row and s.max_row > 1), wb.worksheets[0])
		sheet = ws.title
		raw = ws.iter_rows(values_only=True)
	elif ext == "xls":
		import xlrd

		try:
			book = xlrd.open_workbook(file_contents=content)
		except Exception:
			raise ToolError("Could not open this Excel file. Save it as .xlsx or .csv and try again.")
		ws = book.sheet_by_index(0)
		sheet = ws.name

		def _xls_rows():
			for i in range(ws.nrows):
				row = []
				for c in ws.row(i):
					if c.ctype == xlrd.XL_CELL_DATE:
						row.append(xlrd.xldate.xldate_as_datetime(c.value, book.datemode))
					else:
						row.append(c.value if c.value != "" else None)
				yield row

		raw = _xls_rows()
	else:
		from frappe.utils.csvutils import read_csv_content

		try:
			raw = read_csv_content(content)
		except Exception:
			frappe.clear_last_message()
			raise ToolError("Could not read this CSV file. Save it as UTF-8 CSV and try again.")

	header, rows = None, []
	for r in raw:
		r = [_cell(v) for v in r]
		if not any(v not in (None, "") for v in r):
			continue
		if header is None:
			header = _header(r)
			continue
		rows.append(r[: len(header)] + [None] * (len(header) - len(r)))
		if len(rows) >= MAX_ROWS:
			break
	return sheet, header or [], rows


def _header(cells):
	out, seen = [], set()
	for i, c in enumerate(cells):
		name = re.sub(r"\s+", " ", str(c)).strip() if c not in (None, "") else f"Column {i + 1}"
		base, n = name, 2
		while name.lower() in seen:
			name, n = f"{base} {n}", n + 1
		seen.add(name.lower())
		out.append(name)
	# Drop trailing unnamed empty columns.
	while out and out[-1].startswith("Column ") and len(out) > 1:
		out.pop()
	return out


def _read_pdf(content):
	from pypdf import PdfReader

	try:
		reader = PdfReader(io.BytesIO(content))
		pages = [re.sub(r"[ \t\xa0]+", " ", p.extract_text() or "").strip() for p in reader.pages[:200]]
	except Exception:
		raise ToolError("Could not read this PDF.")
	text = "\n\n".join(f"[Page {i + 1}]\n{t}" for i, t in enumerate(pages) if t)
	if not text.strip():
		raise ToolError("This PDF has no readable text (it is probably a scanned image).")
	return text, len(reader.pages)


def _number(v):
	if isinstance(v, bool):
		return None
	if isinstance(v, (int, float)):
		return v
	if isinstance(v, str):
		s = re.sub(r"[,\s₹$€£]", "", v)
		if re.fullmatch(r"-?\d+(\.\d+)?", s):
			return float(s)
	return None


def _column_types(info):
	types = []
	for i in range(len(info["columns"])):
		values = [r[i] for r in info["rows"][:500] if r[i] not in (None, "")]
		if not values:
			types.append("empty")
		elif sum(_number(v) is not None for v in values) >= 0.8 * len(values):
			types.append("number")
		elif sum(bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", str(v))) for v in values) >= 0.8 * len(values):
			types.append("date")
		else:
			types.append("text")
	return types


# ─────────────────────────────────────────────────────────────────────────────
# What the AI sees
# ─────────────────────────────────────────────────────────────────────────────


def prompt_context(info):
	if info["kind"] == "table":
		cols = ", ".join(f"{c} ({t})" for c, t in zip(info["columns"][:40], info["types"][:40]))
		sample = "\n".join(
			" | ".join("" if v is None else str(v)[:40] for v in r[:40]) for r in info["rows"][:SAMPLE_ROWS]
		)
		return (
			f'ATTACHED FILE "{info["file_name"]}": spreadsheet with {len(info["rows"])} data rows.\n'
			f"Columns: {cols}\nFirst rows:\n{sample}\n"
			"- Questions about this file: use file_query for totals, counts, top-N and lists (never add rows yourself). "
			"Column names must match exactly."
		)
	text = info["text"]
	shown = text[:TEXT_TO_AI]
	more = (
		f"\n[... {len(text) - TEXT_TO_AI} more characters: use file_search to find other parts]" if len(text) > TEXT_TO_AI else ""
	)
	pages = f", {info['pages']} pages" if info.get("pages") else ""
	return f'ATTACHED FILE "{info["file_name"]}"{pages}. Text:\n{shown}{more}\n- Answer questions about it from this text and quote figures exactly.'


def tool_schemas(ctx, info):
	from bee_ai.engine.tools import _fn

	if info["kind"] != "table":
		return [
			_fn(
				"file_search",
				"Find the passages of the attached file that mention some words.",
				{"text": {"type": "string"}},
				["text"],
			)
		]
	out = [
		_fn(
			"file_query",
			"Read the attached spreadsheet: list rows, or count/sum/avg/min/max with optional grouping. The user sees the result as a table/chart.",
			{
				"columns": {"type": "array", "items": {"type": "string"}, "description": "Columns to list (no metrics)"},
				"metrics": {"type": "array", "items": {"type": "object"}, "description": '[{"fn":"sum","column":"Amount"}] or [{"fn":"count"}]'},
				"group_by": {"type": "array", "items": {"type": "string"}},
				"filters": {"type": "array", "items": {"type": "array"}, "description": "[column, operator, value]; operators = != > < >= <= like in"},
				"order_by": {"type": "string", "description": "Column or metric label, add ' desc' to reverse"},
				"limit": {"type": "integer"},
			},
			[],
		)
	]
	if import_allowed(ctx):
		out.append(
			_fn(
				"prepare_import",
				"Import the spreadsheet into a DocType: one new record per row (mode create), or change existing records "
				"found by a key column (mode update). Map file columns to fields (check describe_doctype). Runs only after the user clicks Confirm.",
				{
					"doctype": {"type": "string"},
					"mapping": {"type": "object", "description": '{"File column": "fieldname"}'},
					"defaults": {"type": "object", "description": "Same value for every row, e.g. {\"customer_group\": \"Commercial\"}"},
					"mode": {"type": "string", "enum": ["create", "update"], "description": "Default create"},
					"key_column": {"type": "string", "description": "update only: file column that identifies the record"},
					"key_field": {"type": "string", "description": "update only: field that column matches; default name (the ID)"},
					"submit": {"type": "boolean", "description": "Also submit each record. Only when the user asks to submit."},
				},
				["doctype", "mapping"],
			)
		)
	return out


def import_allowed(ctx):
	return bool(cint(ctx.settings.get("enable_file_import")) and ctx.can_write)


def import_block_reason(ctx):
	"""Why prepare_import is not offered, so the AI can tell the user which setting to change."""
	if not cint(ctx.settings.get("enable_file_import")):
		return "Import Rows from Excel/CSV is off in Bee AI Settings > Features > Files"
	if not ctx.can_write:
		return "the user's role has no Write in Bee AI Settings > Access & Limits, or no DocType is allowed for Create/Update"
	return None


# ─────────────────────────────────────────────────────────────────────────────
# Tools
# ─────────────────────────────────────────────────────────────────────────────


def _info(ctx):
	info = getattr(ctx, "file_info", None)
	if not info:
		raise ToolError("No file is attached.")
	return info


def _col_index(info, name):
	if name is None:
		raise ToolError("column missing")
	cols = info["columns"]
	lower = [c.lower() for c in cols]
	key = str(name).strip().lower()
	if key in lower:
		return lower.index(key)
	import difflib

	close = difflib.get_close_matches(str(name), cols, n=3, cutoff=0.6)
	raise ToolError(f"No column '{name}'." + (f" Did you mean {', '.join(close)}?" if close else f" Columns: {', '.join(cols[:30])}"))


def _match(v, op, target):
	if op == "is":
		return (v not in (None, "")) == (str(target).lower() == "set")
	if op in ("like", "not like"):
		hit = str(target).strip("%").lower() in str(v or "").lower()
		return hit if op == "like" else not hit
	if op in ("in", "not in"):
		items = target if isinstance(target, list) else [t.strip() for t in str(target).split(",")]
		hit = str(v or "").lower() in {str(t).lower() for t in items}
		return hit if op == "in" else not hit
	a, b = _number(v), _number(target)
	if a is None or b is None:
		a, b = str(v or "").lower(), str(target or "").lower()
	try:
		return {"=": a == b, "!=": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]
	except TypeError:
		return False


def _filtered(info, filters):
	conds = []
	for f in filters or []:
		if not isinstance(f, (list, tuple)) or len(f) < 2:
			raise ToolError("Each filter is [column, operator, value].")
		col, op, val = (f[0], "=", f[1]) if len(f) == 2 else (f[0], str(f[1]).lower(), f[2])
		if op not in OPS:
			raise ToolError(f"Operator '{op}' is not supported.")
		conds.append((_col_index(info, col), op, val))
	return [r for r in info["rows"] if all(_match(r[i], op, val) for i, op, val in conds)]


def file_query(ctx, columns=None, metrics=None, group_by=None, filters=None, order_by=None, limit=None):
	info = _info(ctx)
	if info["kind"] != "table":
		raise ToolError("The attached file is not a spreadsheet.")
	rows = _filtered(info, filters)
	limit = min(cint(limit) or (20 if not metrics else 50), ctx.max_rows_display)
	types = info["types"]

	if not metrics and not group_by:
		idx = [_col_index(info, c) for c in (columns or info["columns"][:8])]
		cols = [{"key": f"c{i}", "label": info["columns"][i], "fieldtype": "Float" if types[i] == "number" else "Data"} for i in idx]
		out = [{f"c{i}": r[i] for i in idx} for r in rows]
		out = _sort(out, cols, order_by)[:limit]
		result = {"row_count": len(out), "total_matching": len(rows), "rows": [{c["label"]: o[c["key"]] for c in cols} for o in out[: ctx.max_rows_ai]]}
		display = {"type": "table", "title": info["file_name"], "columns": cols, "rows": out} if out else None
		return ToolResult(_compact(result), display=display)

	metrics = metrics or [{"fn": "count"}]
	gidx = [_col_index(info, g) for g in (group_by or [])[:2]]
	mdefs = []
	for m in metrics[:4]:
		fn = str((m or {}).get("fn") or "count").lower()
		if fn not in AGG:
			raise ToolError(f"fn must be one of {', '.join(sorted(AGG))}.")
		col = (m or {}).get("column") or (m or {}).get("field")
		ci = _col_index(info, col) if fn != "count" or col else None
		label = "Count" if fn == "count" and ci is None else f"{fn.title()} of {info['columns'][ci]}"
		mdefs.append((fn, ci, label))

	groups = {}
	for r in rows:
		key = tuple(r[i] for i in gidx)
		groups.setdefault(key, []).append(r)
	if not gidx and not groups:
		groups[()] = []

	cols = [{"key": f"g{n}", "label": info["columns"][i], "fieldtype": "Data"} for n, i in enumerate(gidx)]
	cols += [{"key": f"m{n}", "label": label, "fieldtype": "Int" if fn == "count" else "Float"} for n, (fn, _ci, label) in enumerate(mdefs)]
	out = []
	for key, grows in groups.items():
		rec = {f"g{n}": (v if v not in (None, "") else "(blank)") for n, v in enumerate(key)}
		for n, (fn, ci, _label) in enumerate(mdefs):
			if fn == "count":
				rec[f"m{n}"] = len(grows) if ci is None else sum(1 for r in grows if r[ci] not in (None, ""))
				continue
			nums = [x for x in (_number(r[ci]) for r in grows) if x is not None]
			if fn == "sum":
				rec[f"m{n}"] = round(sum(nums), 2)
			elif fn == "avg":
				rec[f"m{n}"] = round(sum(nums) / len(nums), 2) if nums else None
			elif nums:
				rec[f"m{n}"] = min(nums) if fn == "min" else max(nums)
			else:
				rec[f"m{n}"] = None
		out.append(rec)
	if gidx and not order_by:
		order_by = f"{mdefs[0][2]} desc"
	out = _sort(out, cols, order_by)
	total_groups = len(out)
	out = out[:limit]
	labelled = [{c["label"]: o[c["key"]] for c in cols} for o in out]
	result = {"rows": labelled[: ctx.max_rows_ai], "row_count": total_groups, "rows_used": len(rows)}
	if total_groups > len(out):
		result["note"] = f"Showing top {len(out)} of {total_groups} groups."
	display = None
	if gidx and out:
		display = {
			"type": "table",
			"title": " & ".join(m[2] for m in mdefs[:2]) + " by " + " & ".join(info["columns"][i] for i in gidx),
			"columns": cols,
			"rows": out,
			"chart": {"label_keys": [c["key"] for c in cols if c["key"].startswith("g")], "value_keys": [c["key"] for c in cols if c["key"].startswith("m")]},
		}
	return ToolResult(_compact(result), display=display)


def _sort(rows, cols, order_by):
	if not order_by:
		return rows
	parts = str(order_by).strip().rsplit(" ", 1)
	desc = len(parts) == 2 and parts[1].lower() == "desc"
	name = parts[0] if len(parts) == 2 and parts[1].lower() in ("asc", "desc") else str(order_by).strip()
	col = next((c for c in cols if c["label"].lower() == name.lower() or c["key"] == name), None)
	if not col:
		return rows
	k = col["key"]

	def sort_key(r):
		n = _number(r.get(k))
		return (0, n) if n is not None else (1, str(r.get(k) or ""))

	return sorted(rows, key=sort_key, reverse=desc)


def file_search(ctx, text):
	info = _info(ctx)
	words = [w for w in re.findall(r"\w+", str(text).lower()) if len(w) > 2]
	if not words:
		raise ToolError("Give some words to look for.")
	body = info["text"] if info["kind"] == "text" else "\n".join(" | ".join(str(v or "") for v in r) for r in info["rows"])
	chunks = [body[i : i + 800] for i in range(0, len(body), 700)]
	scored = sorted(((sum(c.lower().count(w) for w in words), i, c) for i, c in enumerate(chunks)), reverse=True)
	hits = [c for score, _i, c in scored[:4] if score]
	if not hits:
		return ToolResult("No passage mentions those words.")
	return ToolResult("\n---\n".join(hits))


def _truthy(v):
	return v in (True, 1, "1", "true", "True", "yes")


def prepare_import(ctx, doctype, mapping=None, defaults=None, mode="create", key_column=None, key_field=None, submit=False):
	from bee_ai.engine.features import _stash
	from bee_ai.engine.tools import _not_allowed

	info = _info(ctx)
	if info["kind"] != "table":
		raise ToolError("Only spreadsheets (Excel/CSV) can be imported.")
	if not import_allowed(ctx):
		raise ToolError(f"Importing is not allowed: {import_block_reason(ctx)}. Tell the user this.")
	doctype = _resolve_doctype(doctype)
	meta = frappe.get_meta(doctype)
	mode = "update" if str(mode or "").lower().startswith("updat") else "create"
	submit = _truthy(submit) and bool(meta.is_submittable)
	_not_allowed(ctx, doctype, "write" if mode == "update" else "create")
	if submit:
		_not_allowed(ctx, doctype, "submit")
	if not isinstance(mapping, dict):
		mapping = {}
	cols = {str(fieldname): _col_index(info, col) for col, fieldname in mapping.items() if fieldname and fieldname != "name"}
	key = None
	if mode == "update":
		key_field = key_field or "name"
		if not key_column:
			# The model often maps the ID column as {"ID": "name"}.
			key_column = next((col for col, f in mapping.items() if f == (key_field or "name")), None)
		if not key_column:
			raise ToolError("For update, give key_column: the file column that holds the record ID (or a unique field with key_field).")
		if key_field != "name" and not meta.get_field(key_field):
			raise ToolError(f"{doctype} has no field '{key_field}'.")
		key = {"index": _col_index(info, key_column), "field": key_field}
		cols.pop(key_field, None)
	if not cols and not (mode == "update" and submit):
		raise ToolError('mapping must be {"File column": "fieldname"}.')
	defaults = defaults if isinstance(defaults, dict) else {}
	limit = cint(ctx.settings.get("max_import_rows")) or 500
	if len(info["rows"]) > limit:
		raise ToolError(f"The file has {len(info['rows'])} rows; the limit is {limit} per import. Ask the user to split the file.")

	# Check the first row the way it will be saved, so mistakes show up before Confirm.
	values, problems = build_row(doctype, info["rows"][0], cols, defaults, mode)
	if key:
		target = find_record(doctype, key, info["rows"][0])
		if not target:
			problems.append(f"row 2: no {doctype} with {key['field']} = '{info['rows'][0][key['index']]}'")
	if problems:
		raise ToolError("Cannot prepare the import: " + "; ".join(problems[:6]))
	shown = ", ".join(f"{info['columns'][i]} → {f}" for f, i in cols.items())
	n = len(info["rows"])
	what = f"{n} new {doctype}" if mode == "create" else f"{n} existing {doctype} (matched on {info['columns'][key['index']]} → {key['field']})"
	if submit:
		what += ", then submit each"
	elif mode == "create" and meta.is_submittable:
		what += " (drafts)"
	summary = {"Create" if mode == "create" else "Update": what, "From file": info["file_name"]}
	if shown:
		summary["Columns"] = shown
	if values:
		summary["First row"] = ", ".join(f"{k}: {v}" for k, v in list(values.items())[:5])
	verb = "Import" if mode == "create" else "Update"
	action = _stash(
		ctx,
		"import",
		{"file": ctx.file_name, "doctype": doctype, "cols": cols, "defaults": defaults, "mode": mode, "key": key, "submit": submit},
		f"{verb} {n} {doctype} records" + (" and submit" if submit else ""),
		summary,
	)
	return ToolResult(
		_compact({"status": "awaiting user confirmation", "rows": n, "doctype": doctype, "mode": mode}) + " Ask the user to click Confirm.",
		action=action,
	)


def find_record(doctype, key, row):
	v = row[key["index"]] if key["index"] < len(row) else None
	if v in (None, ""):
		return None
	v = str(v).strip()
	if key["field"] == "name":
		return v if frappe.db.exists(doctype, v) else None
	return frappe.db.get_value(doctype, {key["field"]: v}, "name")


def build_row(doctype, row, cols, defaults, mode="create"):
	"""Values for one record from a spreadsheet row, with types converted and fields checked."""
	from bee_ai.engine.tools import _permitted_fieldnames, _validate_values

	meta = frappe.get_meta(doctype)
	raw = dict(defaults)
	for field, i in cols.items():
		v = row[i] if i < len(row) else None
		if v in (None, ""):
			continue
		df = meta.get_field(field)
		if df and df.fieldtype in ("Date", "Datetime"):
			try:
				v = str(getdate(v))
			except Exception:
				pass
		elif df and df.fieldtype in ("Currency", "Float", "Percent"):
			v = flt(_number(v) if _number(v) is not None else v)
		elif df and df.fieldtype in ("Int", "Check"):
			v = cint(_number(v) if _number(v) is not None else v)
		else:
			v = str(v)
		raw[field] = v
	values, problems = _validate_values(meta, raw, "write" if mode == "update" else "create", _permitted_fieldnames(meta, "write"))
	if mode == "update":
		return values, problems
	missing = [
		df.label or df.fieldname
		for df in meta.fields
		if cint(df.reqd) and not df.default and df.fieldname not in values and not cint(df.read_only)
		and df.fieldtype not in ("Table", "Table MultiSelect", "Section Break", "Column Break", "Tab Break") and not df.fetch_from
		and df.fieldname not in ("naming_series", "company", "currency", "posting_date", "transaction_date")
	]
	if missing:
		problems.append("missing required: " + ", ".join(missing))
	return values, problems


def _save_row(action, row):
	"""Create or update (and submit) one record. Returns its name; raises on any ERPNext error."""
	doctype = action["doctype"]
	mode = action.get("mode") or "create"
	values, problems = build_row(doctype, row, action["cols"], action.get("defaults") or {}, mode)
	if problems:
		raise frappe.ValidationError("; ".join(problems[:2]))
	if mode == "update":
		key = action["key"]
		name = find_record(doctype, key, row)
		if not name:
			raise frappe.DoesNotExistError(f"no {doctype} with {key['field']} = '{row[key['index']] if key['index'] < len(row) else ''}'")
		doc = frappe.get_doc(doctype, name)
		if values:
			doc.check_permission("write")
			if doc.docstatus == 1:
				locked = [k for k in values if not cint(doc.meta.get_field(k).allow_on_submit)]
				if locked:
					raise frappe.ValidationError(f"{name} is submitted, {', '.join(locked[:3])} cannot be changed")
			doc.update(values)
			doc.save()
	else:
		doc = frappe.get_doc({"doctype": doctype, **values})
		if hasattr(doc, "set_missing_values"):
			try:
				doc.set_missing_values()
			except Exception:
				frappe.clear_last_message()
		doc.insert()
	if action.get("submit") and doc.docstatus == 0:
		doc.check_permission("submit")
		doc.submit()
	return doc.name


def run_import(action):
	"""Called after Confirm. Each row is saved as the user, with their permissions; failures do not stop the rest,
	and each failure keeps ERPNext's own message."""
	from bee_ai.engine.tools import error_text

	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	if not cint(settings.get("enable_file_import")) or not acc.feature_enabled("uploads", access, settings):
		frappe.throw("Importing from files is turned off in Bee AI Settings.", frappe.PermissionError)
	doctype = action["doctype"]
	mode = action.get("mode") or "create"
	for op in ["write" if mode == "update" else "create"] + (["submit"] if action.get("submit") else []):
		reason = acc.write_denied_reason(doctype, op, access, settings)
		if reason:
			frappe.throw(reason, frappe.PermissionError)
	info = load(action["file"])
	done, failed = [], []
	for n, row in enumerate(info["rows"], start=2):
		frappe.db.savepoint("bee_import")
		try:
			done.append(_save_row(action, row))
		except Exception as e:
			frappe.db.rollback(save_point="bee_import")
			failed.append({"row": n, "error": error_text(e)[:200]})
			frappe.clear_last_message()
			frappe.local.message_log = []
	slug = frappe.scrub(doctype).replace("_", "-")
	total = len(info["rows"])
	hi = action.get("lang") == "hi"
	if mode == "update":
		verb = "update aur submit" if action.get("submit") else "update"
		en_verb = "Updated and submitted" if action.get("submit") else "Updated"
	else:
		verb = "ban kar submit" if action.get("submit") else ("draft mein ban" if frappe.get_meta(doctype).is_submittable else "ban")
		en_verb = "Created and submitted" if action.get("submit") else ("Created as drafts" if frappe.get_meta(doctype).is_submittable else "Created")
	if hi:
		msg = f"{len(done)} / {total} {doctype} records {verb} gaye." if done else f"Ek bhi {doctype} record import nahi hua."
		if failed:
			msg += f" {len(failed)} rows nahi ho payi, neeche reason dekhein."
	else:
		msg = f"{en_verb}: {len(done)} of {total} {doctype} records." if done else f"No {doctype} record was imported."
		if failed:
			msg += f" {len(failed)} rows failed, see the reasons below."
	return {
		"ok": 1 if done else 0,
		"partial": 1 if done and failed else 0,
		"doctype": doctype,
		"name": f"Open {doctype} list",
		"url": f"/app/{slug}",
		"message": (("Ho gaya. " if hi else "Done. ") if done else ("Nahi ho paya. " if hi else "Not done. ")) + msg,
		"records": done[:20],
		"failed": [f"Row {f['row']}: {f['error']}" for f in failed[:15]] + ([f"… {len(failed) - 15} more"] if len(failed) > 15 else []),
	}


TOOLS = {"file_query": file_query, "file_search": file_search, "prepare_import": prepare_import}

PROGRESS_LABELS = {
	"file_query": "Reading your file…",
	"file_search": "Searching your file…",
	"prepare_import": "Preparing the import…",
}
