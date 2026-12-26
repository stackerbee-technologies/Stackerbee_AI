"""Phase 3 tools: forecasts, notifications, scheduled alerts, document files and form customization.
Each one is switched on in Bee AI Settings > Features and allowed per role in Access & Limits."""

import json
import math
import re
import uuid

import frappe
from frappe.utils import add_days, add_months, cint, flt, getdate, nowdate

from bee_ai.engine import access as acc
from bee_ai.engine.tools import (
	ToolError,
	ToolResult,
	_check_read,
	_compact,
	_lang,
	_resolve_doctype,
	aggregate,
)

ACTION_TTL = 1800


def _stash(ctx, kind, payload, label, summary):
	action_id = uuid.uuid4().hex[:16]
	frappe.cache().set_value(
		f"bee_ai:action:{action_id}",
		{"id": action_id, "user": ctx.user, "kind": kind, "lang": _lang(ctx), **payload},
		expires_in_sec=ACTION_TTL,
	)
	return {"id": action_id, "kind": kind, "label": label, "values": summary}


# ─────────────────────────────────────────────────────────────────────────────
# Forecast
# ─────────────────────────────────────────────────────────────────────────────


def _period_start(unit, periods_back):
	today = getdate(nowdate())
	if unit == "month":
		return add_months(today.replace(day=1), -periods_back)
	if unit == "quarter":
		q_start = today.replace(month=((today.month - 1) // 3) * 3 + 1, day=1)
		return add_months(q_start, -3 * periods_back)
	return today.replace(year=today.year - periods_back, month=1, day=1)


def _next_label(label, unit):
	if unit == "month":
		y, m = map(int, label.split("-"))
		return f"{y + m // 12}-{m % 12 + 1:02d}"
	if unit == "quarter":
		y, q = label.split("-Q")
		y, q = int(y), int(q)
		return f"{y + q // 4}-Q{q % 4 + 1}"
	return str(int(label) + 1)


def _current_label(unit):
	today = getdate(nowdate())
	if unit == "month":
		return f"{today.year}-{today.month:02d}"
	if unit == "quarter":
		return f"{today.year}-Q{(today.month - 1) // 3 + 1}"
	return str(today.year)


def _fill_gaps(series, unit, stop_before):
	"""Missing periods mean zero activity; leaving them out would bend the trend.
	Runs from the first period with data up to (not including) the current, unfinished period."""
	values = dict(series)
	out, label = [], series[0][0]
	while label != stop_before and len(out) < 400:
		out.append((label, values.get(label, 0.0)))
		label = _next_label(label, unit)
	return out


def forecast(ctx, doctype, metric=None, date_field=None, unit="month", periods=3, filters=None, history=None):
	if not acc.feature_enabled("predictions", ctx.access, ctx.settings):
		raise ToolError("Predictions are turned off in Bee AI Settings.")
	unit = (unit or "month").lower()
	if unit not in ("month", "quarter", "year"):
		unit = "month"
	periods = min(max(cint(periods) or 3, 1), 12)
	history = min(max(cint(history) or {"month": 36, "quarter": 12, "year": 6}[unit], 4), 60)
	metric = metric or {"fn": "count"}
	if isinstance(metric, str):
		metric = {"fn": "sum", "field": metric}

	doctype = _resolve_doctype(doctype)
	meta = _check_read(ctx, doctype)
	date_field = date_field or next(
		(f for f in ("posting_date", "transaction_date", "date", "attendance_date") if meta.get_field(f)), "creation"
	)
	flt_list = list(filters or [])
	flt_list.append([date_field, ">=", str(_period_start(unit, history))])
	# Leave out the current, unfinished period: it would look like a drop.
	cur = _current_label(unit)

	res = aggregate(
		ctx, doctype, metrics=[metric], period={"field": date_field, "unit": unit}, filters=flt_list, limit=200
	)
	if res.text.startswith("ERROR") or not res.display:
		return res if res.text.startswith("ERROR") else ToolResult("No history found for this, so I cannot forecast it.")
	value_key = res.display["chart"]["value_keys"][0]
	value_col = next(c for c in res.display["columns"] if c["key"] == value_key)
	series = [(r["period"], flt(r.get(value_key))) for r in res.display["rows"] if r.get("period") and r["period"] < cur]
	if not series:
		return ToolResult("No completed periods of history found.")
	series = _fill_gaps(series, unit, cur)
	values = [v for _l, v in series]
	if len(values) < 4:
		return ToolResult(_compact({"error": "not enough history", "periods_found": len(values), "need": 4}))

	season = {"month": 12, "quarter": 4}.get(unit)
	method = ""
	preds = []
	if season and len(values) >= 2 * season:
		last, prev_year = sum(values[-season:]), sum(values[-2 * season : -season])
		growth = (last / prev_year) if prev_year else 1.0
		growth = min(max(growth, 0.5), 2.0)
		preds = [values[-season + (h % season)] * growth for h in range(periods)]
		fitted = [values[i - season] * growth for i in range(season, len(values))]
		actual = values[season:]
		method = f"same period last year × recent growth ({(growth - 1) * 100:+.1f}%)"
	else:
		window = values[-12:]
		n = len(window)
		xs = list(range(n))
		mx, my = sum(xs) / n, sum(window) / n
		sxx = sum((x - mx) ** 2 for x in xs) or 1
		slope = sum((x - mx) * (y - my) for x, y in zip(xs, window)) / sxx
		intercept = my - slope * mx
		preds = [intercept + slope * (n + h) for h in range(periods)]
		fitted = [intercept + slope * x for x in xs]
		actual = window
		method = f"trend over the last {n} {unit}s ({'rising' if slope > 0 else 'falling' if slope < 0 else 'flat'} by about {abs(slope):,.0f} per {unit})"

	resid = [a - f for a, f in zip(actual, fitted)]
	sd = math.sqrt(sum(r * r for r in resid) / max(len(resid) - 1, 1)) if resid else 0
	nonneg = all(v >= 0 for v in values)
	rows, label = [], series[-1][0]
	for _l, v in series[-12:]:
		rows.append({"period": _l, "value": round(v, 2), "type": "Actual", "low": None, "high": None})
	for h, p in enumerate(preds):
		label = _next_label(label, unit)
		band = 1.28 * sd * math.sqrt(h + 1)
		p = max(p, 0) if nonneg else p
		rows.append(
			{
				"period": label,
				"value": round(p, 2),
				"type": "Forecast",
				"low": round(max(p - band, 0) if nonneg else p - band, 2),
				"high": round(p + band, 2),
			}
		)
	ftype = value_col.get("fieldtype") or "Float"
	display = {
		"type": "table",
		"title": f"Forecast: {value_col.get('label')}",
		"doctype": doctype,
		"columns": [
			{"key": "period", "label": "Period", "fieldtype": "Data"},
			{"key": "type", "label": "Type", "fieldtype": "Data"},
			{"key": "value", "label": value_col.get("label"), "fieldtype": ftype},
			{"key": "low", "label": "Likely Low", "fieldtype": ftype},
			{"key": "high", "label": "Likely High", "fieldtype": ftype},
		],
		"rows": rows,
		"chart": {"label_keys": ["period"], "value_keys": ["value"], "forecast_from": len(rows) - len(preds)},
	}
	out = {
		"method": method,
		"history_used": len(values),
		"forecast": [{k: r[k] for k in ("period", "value", "low", "high")} for r in rows if r["type"] == "Forecast"],
		"last_actuals": [{"period": r["period"], "value": r["value"]} for r in rows if r["type"] == "Actual"][-4:],
		"note": "Range is roughly 80% likely. Tell the user this is an estimate from past data, and the method in plain words.",
	}
	return ToolResult(_compact(out), display=display)


# ─────────────────────────────────────────────────────────────────────────────
# Notifications and alerts
# ─────────────────────────────────────────────────────────────────────────────


def _resolve_users(users=None, roles=None):
	found, problems = [], []
	for u in users or []:
		u = str(u).strip()
		if not u:
			continue
		name = None
		if frappe.db.exists("User", u):
			name = u
		else:
			matches = frappe.get_all(
				"User",
				filters={"enabled": 1, "user_type": "System User"},
				or_filters={"full_name": ["like", f"%{u}%"], "name": ["like", f"%{u}%"]},
				pluck="name",
				limit=3,
			)
			if len(matches) == 1:
				name = matches[0]
			elif matches:
				problems.append(f"'{u}' matches several users: {', '.join(matches)}")
			else:
				problems.append(f"no user matches '{u}'")
		if name:
			found.append(name)
	for r in roles or []:
		if not frappe.db.exists("Role", r):
			problems.append(f"role '{r}' not found")
			continue
		found += frappe.get_all(
			"Has Role",
			filters={"role": r, "parenttype": "User", "parent": ["not in", ["Administrator", "Guest"]]},
			pluck="parent",
			limit=200,
		)
	found = [u for u in dict.fromkeys(found) if frappe.db.get_value("User", u, "enabled")]
	return found[:200], problems


def prepare_notification(ctx, subject, message, users=None, roles=None, channel=None):
	if not acc.feature_enabled("notifications", ctx.access, ctx.settings):
		raise ToolError("Sending notifications is not enabled for this user.")
	subject = str(subject or "").strip()[:140]
	message = str(message or "").strip()[:3000]
	if not subject or not message:
		raise ToolError("subject and message are required.")
	if isinstance(users, str):
		users = [users]
	if isinstance(roles, str):
		roles = [roles]
	recipients, problems = _resolve_users(users, roles)
	if problems:
		raise ToolError("; ".join(problems) + ". Ask the user who exactly should receive it.")
	if not recipients:
		raise ToolError("No recipients. Ask the user who should receive it.")
	channel = ctx.settings.notification_channel or "System Notification"
	names = [frappe.utils.get_fullname(u) for u in recipients[:8]]
	summary = {
		"to": ", ".join(names) + (f" +{len(recipients) - 8} more" if len(recipients) > 8 else ""),
		"via": channel,
		"subject": subject,
		"message": message,
	}
	action = _stash(
		ctx,
		"notification",
		{"recipients": recipients, "subject": subject, "message": message, "channel": channel},
		f"Send notification to {len(recipients)} {'person' if len(recipients) == 1 else 'people'}",
		summary,
	)
	return ToolResult(_compact({"status": "awaiting user confirmation", **summary}) + " Ask the user to click Confirm to send.", action=action)


def send_notification(recipients, subject, message, channel, from_user=None):
	from_user = from_user or frappe.session.user
	html = frappe.utils.md_to_html(message) or frappe.utils.escape_html(message)
	if channel in ("System Notification", "System Notification and Email"):
		for u in recipients:
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					"subject": frappe.utils.escape_html(subject),
					"email_content": html,
					"for_user": u,
					"from_user": from_user,
					"type": "Alert",
				}
			).insert(ignore_permissions=True)
	if channel in ("Email", "System Notification and Email"):
		emails = [e for e in (frappe.db.get_value("User", u, "email") for u in recipients) if e]
		if emails:
			frappe.sendmail(recipients=emails, subject=subject, message=html, delayed=True)
	return len(recipients)


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def prepare_alert(ctx, question, frequency="Daily", hour=9, weekday=None, day_of_month=None, users=None, title=None, channel=None):
	if not acc.feature_enabled("alerts", ctx.access, ctx.settings):
		raise ToolError("Scheduled alerts are not enabled for this user.")
	question = str(question or "").strip()[:500]
	if not question:
		raise ToolError("question is required: what should be asked on schedule?")
	frequency = str(frequency or "Daily").title()
	if frequency not in ("Daily", "Weekly", "Monthly"):
		raise ToolError("frequency must be Daily, Weekly or Monthly.")
	hour = min(max(cint(hour), 0), 23)
	if weekday:
		weekday = str(weekday).title()
		if weekday not in WEEKDAYS:
			raise ToolError("weekday must be Monday..Sunday.")
	if isinstance(users, str):
		users = [users]
	recipients, problems = _resolve_users(users) if users else ([ctx.user], [])
	if problems:
		raise ToolError("; ".join(problems))
	channel = {"whatsapp": "WhatsApp", "email and whatsapp": "Email and WhatsApp", "email": "Email", "notification": "System Notification"}.get(
		str(channel or "").strip().lower(), channel
	)
	channels = ["System Notification", "Email", "System Notification and Email"]
	if cint(ctx.settings.get("enable_whatsapp")):
		channels += ["WhatsApp", "Email and WhatsApp"]
	if channel not in channels:
		channel = ctx.settings.notification_channel or "Email"
	when = {"Daily": f"every day at {hour:02d}:00", "Weekly": f"every {weekday or 'Monday'} at {hour:02d}:00", "Monthly": f"day {cint(day_of_month) or 1} of every month at {hour:02d}:00"}[frequency]
	title = (title or question)[:140]
	summary = {"question": question, "when": when, "to": ", ".join(frappe.utils.get_fullname(u) for u in recipients[:8]), "via": channel}
	action = _stash(
		ctx,
		"alert",
		{
			"values": {
				"title": title,
				"question": question,
				"frequency": frequency,
				"send_at_hour": hour,
				"weekday": weekday or "Monday",
				"day_of_month": cint(day_of_month) or 1,
				"channel": channel,
				"recipients": [{"user": u} for u in recipients],
			}
		},
		f"Schedule alert: {title}",
		summary,
	)
	return ToolResult(_compact({"status": "awaiting user confirmation", **summary}) + " Ask the user to click Confirm.", action=action)


# ─────────────────────────────────────────────────────────────────────────────
# Documents (letters, reminders, summaries) as PDF files
# ─────────────────────────────────────────────────────────────────────────────


def generate_document(ctx, title, content):
	if not acc.feature_enabled("documents", ctx.access, ctx.settings):
		raise ToolError("Document generation is not enabled for this user.")
	from bee_ai.reports import build_html, html_to_pdf

	title = str(title or "Document").strip()[:120]
	content = str(content or "").strip()
	if len(content) < 20:
		raise ToolError("Write the full document text in content (markdown).")
	html = build_html(title, content, [], settings=ctx.settings, for_pdf=True)
	pdf = html_to_pdf(html)
	fname = (re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-") or "document")[:60]
	if pdf:
		fname, data = f"{fname}.pdf", pdf
	else:
		fname, data = f"{fname}.html", html.encode()
	f = frappe.get_doc({"doctype": "File", "file_name": fname, "content": data, "is_private": 1}).insert(ignore_permissions=True)
	return ToolResult(
		_compact({"status": "created", "file": fname}) + " Tell the user the document is ready to download below. Do not repeat its full text.",
		display={"type": "file", "title": title, "file_name": fname, "file_url": f.file_url},
	)


# ─────────────────────────────────────────────────────────────────────────────
# UI customization (Custom Field / Property Setter only, no code)
# ─────────────────────────────────────────────────────────────────────────────

NEW_FIELD_TYPES = ["Data", "Int", "Float", "Currency", "Date", "Datetime", "Check", "Select", "Link", "Small Text", "Text", "Phone", "Percent"]
PROPERTIES = {
	"label": "Data",
	"hidden": "Check",
	"reqd": "Check",
	"in_list_view": "Check",
	"in_standard_filter": "Check",
	"bold": "Check",
	"read_only": "Check",
	"default": "Text",
	"description": "Text",
	"options": "Text",
}
NO_CUSTOMIZE_MODULES = {"Core", "Custom", "Bee Ai", "Integrations", "Email", "Website", "Desk"}


def prepare_customization(ctx, doctype, change, fieldname=None, label=None, fieldtype=None, options=None, insert_after=None, value=None, prop=None):
	if not acc.feature_enabled("customization", ctx.access, ctx.settings):
		raise ToolError("Form customization is not enabled for this user.")
	doctype = _resolve_doctype(doctype)
	meta = frappe.get_meta(doctype)
	if meta.module in NO_CUSTOMIZE_MODULES or meta.issingle:
		raise ToolError(f"{doctype} cannot be customized from chat.")
	if not (frappe.has_permission("Custom Field", "create") and frappe.has_permission("Property Setter", "create")):
		raise ToolError("You need System Manager rights to customize forms.")
	change = str(change or "").lower().strip()

	if change == "add_field":
		label = str(label or "").strip()
		if not label:
			raise ToolError("label is required for a new field.")
		fieldtype = fieldtype or "Data"
		if fieldtype not in NEW_FIELD_TYPES:
			raise ToolError(f"fieldtype must be one of: {', '.join(NEW_FIELD_TYPES)}.")
		if fieldtype == "Link":
			options = _resolve_doctype(options)
		if fieldtype == "Select":
			if isinstance(options, list):
				options = "\n".join(str(o) for o in options)
			if not options:
				raise ToolError("Select fields need options.")
		fname = frappe.scrub(fieldname or label)[:60]
		if not fname.startswith("custom_"):
			fname = "custom_" + fname
		if meta.get_field(fname):
			raise ToolError(f"Field {fname} already exists on {doctype}.")
		if insert_after and not meta.get_field(insert_after):
			raise ToolError(f"insert_after field '{insert_after}' not found on {doctype}.")
		insert_after = insert_after or (meta.fields[-1].fieldname if meta.fields else None)
		values = {"label": label, "fieldname": fname, "fieldtype": fieldtype, "insert_after": insert_after}
		if options:
			values["options"] = options
		action = _stash(ctx, "customization", {"op": "add_field", "doctype": doctype, "values": values}, f"Add field '{label}' to {doctype}", {**values, "form": doctype})
	elif change in ("set_property", "rename", "hide", "show", "make_mandatory", "make_optional", "show_in_list", "set_default"):
		df = meta.get_field(fieldname or "")
		if not df:
			cands = [f.fieldname for f in meta.fields if (label or fieldname or "").lower() in (f.label or "").lower()]
			raise ToolError(f"Field '{fieldname}' not found on {doctype}." + (f" Did you mean: {', '.join(cands[:4])}?" if cands else ""))
		mapping = {
			"rename": ("label", label or value),
			"hide": ("hidden", 1),
			"show": ("hidden", 0),
			"make_mandatory": ("reqd", 1),
			"make_optional": ("reqd", 0),
			"show_in_list": ("in_list_view", 1),
			"set_default": ("default", value),
		}
		prop, value = mapping.get(change, (prop, value))
		if prop not in PROPERTIES:
			raise ToolError(f"property must be one of: {', '.join(PROPERTIES)}.")
		if prop == "hidden" and cint(value) and cint(df.reqd) and not df.default:
			raise ToolError(f"'{df.label}' is mandatory and has no default, so it cannot be hidden.")
		if value is None or value == "":
			raise ToolError("value is required.")
		values = {"field": f"{df.label} ({df.fieldname})", "property": prop, "from": df.get(prop), "to": value}
		action = _stash(
			ctx,
			"customization",
			{"op": "property", "doctype": doctype, "fieldname": df.fieldname, "prop": prop, "value": value, "ptype": PROPERTIES[prop]},
			f"Change {df.label} on {doctype}",
			{**values, "form": doctype},
		)
	else:
		raise ToolError("change must be add_field, rename, hide, show, make_mandatory, make_optional, show_in_list, set_default or set_property.")
	return ToolResult(_compact({"status": "awaiting user confirmation", **action["values"]}) + " Ask the user to click Confirm.", action=action)


def execute(action):
	"""Run a confirmed Phase 3 action. Permissions are re-checked at this point."""
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	kind = action["kind"]
	if kind == "notification":
		if not acc.feature_enabled("notifications", access, settings):
			frappe.throw("Not allowed.", frappe.PermissionError)
		n = send_notification(action["recipients"], action["subject"], action["message"], action["channel"])
		return {"message": f"Sent to {n} {'person' if n == 1 else 'people'}"}
	if kind == "alert":
		if not acc.feature_enabled("alerts", access, settings):
			frappe.throw("Not allowed.", frappe.PermissionError)
		doc = frappe.get_doc({"doctype": "Bee AI Alert", "enabled": 1, **action["values"]}).insert()
		return {"doctype": doc.doctype, "name": doc.name, "url": doc.get_url(), "message": "Alert scheduled"}
	if kind == "import":
		from bee_ai.engine import files

		return files.run_import(action)
	if kind == "customization":
		if not acc.feature_enabled("customization", access, settings):
			frappe.throw("Not allowed.", frappe.PermissionError)
		if action["op"] == "add_field":
			from frappe.custom.doctype.custom_field.custom_field import create_custom_field

			create_custom_field(action["doctype"], action["values"])
		else:
			from frappe.custom.doctype.property_setter.property_setter import make_property_setter

			make_property_setter(
				action["doctype"], action["fieldname"], action["prop"], action["value"], action["ptype"], validate_fields_for_doctype=False
			)
		frappe.clear_cache(doctype=action["doctype"])
		slug = frappe.scrub(action["doctype"]).replace("_", "-")
		return {"doctype": action["doctype"], "name": f"Open {action['doctype']} form", "url": f"/app/{slug}/new", "message": "Form updated."}
	frappe.throw("Unknown action.")


def tool_schemas(ctx):
	from bee_ai.engine.tools import _FILTERS_SCHEMA, _fn

	out = []
	if acc.feature_enabled("predictions", ctx.access, ctx.settings):
		out.append(
			_fn(
				"forecast",
				"Predict future values (e.g. next month's sales, expected purchases) from past data. Returns forecast with likely low/high and the method.",
				{
					"doctype": {"type": "string"},
					"metric": {"type": "object", "description": 'e.g. {"fn":"sum","field":"grand_total"} or {"fn":"count"}'},
					"date_field": {"type": "string"},
					"unit": {"type": "string", "description": "month|quarter|year"},
					"periods": {"type": "integer", "description": "How many future periods (1-12)"},
					"filters": _FILTERS_SCHEMA,
				},
				["doctype"],
			)
		)
	if acc.feature_enabled("notifications", ctx.access, ctx.settings):
		out.append(
			_fn(
				"prepare_notification",
				"Prepare a notification to users (by email/ID/full name) and/or everyone in roles. Sent only after the user clicks Confirm.",
				{
					"subject": {"type": "string"},
					"message": {"type": "string"},
					"users": {"type": "array", "items": {"type": "string"}},
					"roles": {"type": "array", "items": {"type": "string"}},
				},
				["subject", "message"],
			)
		)
	if acc.feature_enabled("alerts", ctx.access, ctx.settings):
		out.append(
			_fn(
				"prepare_alert",
				"Schedule a question to be answered and sent automatically (daily/weekly/monthly). Saved only after Confirm.",
				{
					"question": {"type": "string", "description": "Standalone question, e.g. 'Total sales yesterday by customer'"},
					"frequency": {"type": "string", "description": "Daily|Weekly|Monthly"},
					"hour": {"type": "integer", "description": "0-23, default 9"},
					"weekday": {"type": "string"},
					"day_of_month": {"type": "integer"},
					"users": {"type": "array", "items": {"type": "string"}, "description": "Defaults to the current user"},
					"channel": {"type": "string", "description": "Email (default), WhatsApp, Email and WhatsApp, or System Notification"},
				},
				["question"],
			)
		)
	if acc.feature_enabled("documents", ctx.access, ctx.settings):
		out.append(
			_fn(
				"generate_document",
				"Create a downloadable PDF (letter, payment reminder, summary, note) from markdown you write. Use real data fetched with other tools.",
				{"title": {"type": "string"}, "content": {"type": "string", "description": "Full document in markdown"}},
				["title", "content"],
			)
		)
	if acc.feature_enabled("customization", ctx.access, ctx.settings):
		out.append(
			_fn(
				"prepare_customization",
				"Change a form's layout without code: add_field, rename, hide, show, make_mandatory, make_optional, show_in_list, set_default. Applied only after Confirm.",
				{
					"doctype": {"type": "string"},
					"change": {"type": "string"},
					"fieldname": {"type": "string", "description": "Existing field (check describe_doctype)"},
					"label": {"type": "string"},
					"fieldtype": {"type": "string"},
					"options": {"type": "string", "description": "Link target DocType, or Select options one per line"},
					"insert_after": {"type": "string"},
					"value": {"type": "string"},
				},
				["doctype", "change"],
			)
		)
	return out


TOOLS = {
	"forecast": forecast,
	"prepare_notification": prepare_notification,
	"prepare_alert": prepare_alert,
	"generate_document": generate_document,
	"prepare_customization": prepare_customization,
}

PROGRESS_LABELS = {
	"forecast": "Forecasting from past {doctype}…",
	"prepare_notification": "Preparing the notification…",
	"prepare_alert": "Preparing the alert…",
	"generate_document": "Writing {title}…",
	"prepare_customization": "Preparing the change to {doctype}…",
}
