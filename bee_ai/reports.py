"""Saved reports and PDF export. Charts are drawn here as plain SVG so they also work in PDFs and emails."""

import json
from html import escape

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, format_date, now_datetime

from bee_ai.engine import access as acc

NUMERIC = {"Currency", "Float", "Int", "Percent"}
PALETTE = ["#f59e0b", "#2490ef", "#29a36a"]
# Default chart palette: distinct hues that read on white and on dark backgrounds.
CHART_PALETTE = ["#2490ef", "#f59e0b", "#22a06b", "#8e5cf6", "#e5484d", "#12a5a5", "#e5578f", "#6b7a8f"]
DEFAULT_CHART_COLOR = "#2490ef"


def _readable(color):
	"""The color as #rrggbb if it is visible on white paper and dark screens, else None."""
	c = (color or "").strip()
	if len(c) == 4 and c.startswith("#"):
		c = "#" + "".join(x * 2 for x in c[1:])
	try:
		rgb = [int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)] if len(c) == 7 and c.startswith("#") else None
	except ValueError:
		rgb = None
	if not rgb:
		return None
	r, g, b = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
	lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
	return c if 0.03 < lum < 0.7 else None


def _brand(settings=None):
	"""Accent for the PDF header line."""
	settings = settings or acc.get_settings()
	return _readable(settings.get("brand_color")) or PALETTE[0]


def chart_palette(settings=None):
	"""Chart colors from Bee AI Settings > Appearance, independent of the brand color."""
	settings = settings or acc.get_settings()
	if (settings.get("chart_colors") or "Multi-colour") == "One colour":
		return [_readable(settings.get("chart_color")) or DEFAULT_CHART_COLOR]
	return list(CHART_PALETTE)


# ─────────────────────────────────────────────────────────────────────────────
# HTML building blocks
# ─────────────────────────────────────────────────────────────────────────────


def _fmt(value, col, currency):
	if value is None or value == "":
		return ""
	ft = col.get("fieldtype")
	try:
		if ft == "Currency":
			return fmt_money(flt(value), currency=currency)
		if ft == "Int":
			return f"{cint(value):,}"
		if ft in ("Float", "Percent"):
			return f"{flt(value):,.2f}"
		if ft == "Date":
			return format_date(value)
	except Exception:
		pass
	return escape(str(value))


def table_html(display, currency):
	cols = display.get("columns") or []
	rows = (display.get("rows") or [])[:200]
	head = "".join(
		f'<th style="text-align:{"right" if c.get("fieldtype") in NUMERIC else "left"}">{escape(str(c.get("label") or c["key"]))}</th>'
		for c in cols
	)
	body = "".join(
		"<tr>"
		+ "".join(
			f'<td style="text-align:{"right" if c.get("fieldtype") in NUMERIC else "left"}">{_fmt(r.get(c["key"]), c, currency)}</td>'
			for c in cols
		)
		+ "</tr>"
		for r in rows
	)
	return f'<table class="bee-r-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _nice_max(v):
	if v <= 0:
		return 1
	import math

	exp = 10 ** math.floor(math.log10(v))
	for m in (1, 2, 2.5, 5, 10):
		if v <= m * exp:
			return m * exp
	return 10 * exp


def _short(v):
	a = abs(v)
	if a >= 1e7:
		return f"{v / 1e7:.1f} Cr"
	if a >= 1e5:
		return f"{v / 1e5:.1f} L"
	if a >= 1e3:
		return f"{v / 1e3:.1f} K"
	return f"{v:,.0f}" if a >= 10 else f"{v:,.2f}"


def chart_svg(display, palette=None, width=640, height=260):
	"""Bar chart for categories, line chart for time periods. Returns '' when the data is not chartable."""
	chart = display.get("chart") or {}
	rows = display.get("rows") or []
	cols = {c["key"]: c for c in display.get("columns") or []}
	value_keys = chart.get("value_keys") or []
	label_keys = chart.get("label_keys") or []
	if not value_keys or not (2 <= len(rows) <= 40):
		return ""
	vk = value_keys[0]
	values = [flt(r.get(vk)) for r in rows]
	labels = [" · ".join(str(r.get(k) if r.get(k) not in (None, "") else "-") for k in label_keys) for r in rows]
	is_trend = any(k in ("period", "day", "week", "year") for k in label_keys)
	palette = [palette] if isinstance(palette, str) else (palette or CHART_PALETTE)
	color = palette[0]

	left, right, top, bottom = 64, 16, 26, 54
	w, h = width - left - right, height - top - bottom
	vmax = _nice_max(max(values + [0]))
	vmin = min(values + [0])
	vmin = -_nice_max(-vmin) if vmin < 0 else 0
	span = (vmax - vmin) or 1

	def y(v):
		return top + h - (v - vmin) / span * h

	parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="Helvetica, Arial, sans-serif" font-size="10">']
	for i in range(5):
		v = vmin + span * i / 4
		yy = y(v)
		parts.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{left + w}" y2="{yy:.1f}" stroke="#e5e7eb"/>')
		parts.append(f'<text x="{left - 6}" y="{yy + 3:.1f}" text-anchor="end" fill="#6b7280">{escape(_short(v))}</text>')

	n = len(values)
	step = w / n
	show_every = max(1, n // 12)
	for i, lab in enumerate(labels):
		if i % show_every:
			continue
		x = left + step * i + step / 2
		lab = lab if len(lab) <= 16 else lab[:15] + "…"
		parts.append(
			f'<text x="{x:.1f}" y="{top + h + 14}" text-anchor="end" fill="#6b7280" transform="rotate(-30 {x:.1f} {top + h + 14})">{escape(lab)}</text>'
		)

	if is_trend:
		pts = [(left + step * i + step / 2, y(v)) for i, v in enumerate(values)]
		n = len(pts)
		path = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(pts))
		area = path + f" L{pts[-1][0]:.1f},{y(max(vmin, 0)):.1f} L{pts[0][0]:.1f},{y(max(vmin, 0)):.1f} Z"
		parts.append(f'<path d="{area}" fill="{color}" fill-opacity="0.12"/>')
		ff = cint(chart.get("forecast_from")) or n
		solid = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(pts[:ff]))
		parts.append(f'<path d="{solid}" fill="none" stroke="{color}" stroke-width="2"/>')
		if ff < n:
			# Forecast continues from the last actual point, dashed.
			dashed = " ".join(f"{'M' if i == 0 else 'L'}{px:.1f},{py:.1f}" for i, (px, py) in enumerate(pts[ff - 1 :]))
			parts.append(f'<path d="{dashed}" fill="none" stroke="{color}" stroke-width="2" stroke-dasharray="5 4"/>')
		for i, (px, py) in enumerate(pts):
			fill = "#fff" if i >= ff else color
			parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="{fill}" stroke="{color}"/>')
	else:
		bw = step * 0.6
		for i, v in enumerate(values):
			x = left + step * i + (step - bw) / 2
			y0, y1 = y(max(v, 0)), y(min(v, 0))
			fill = palette[i % len(palette)]
			parts.append(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(y1 - y0, 0.5):.1f}" rx="2" fill="{fill}"/>')
	parts.append(f'<line x1="{left}" y1="{y(0):.1f}" x2="{left + w}" y2="{y(0):.1f}" stroke="#9ca3af"/>')
	label = (cols.get(vk) or {}).get("label") or vk
	parts.append(f'<text x="4" y="12" fill="#374151" font-weight="bold">{escape(str(label))}</text>')
	parts.append("</svg>")
	return "".join(parts)


REPORT_CSS = """
body{font-family:Helvetica,Arial,sans-serif;color:#1f2937;font-size:12px;margin:0;padding:24px}
.bee-r-head{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid %(brand)s;padding-bottom:10px;margin-bottom:16px}
.bee-r-head h1{font-size:20px;margin:0}
.bee-r-meta{color:#6b7280;font-size:11px;text-align:right}
.bee-r-body h1,.bee-r-body h2,.bee-r-body h3{font-size:14px;margin:16px 0 6px}
.bee-r-body p{line-height:1.55;margin:0 0 8px}
.bee-r-section{margin:18px 0;page-break-inside:avoid}
.bee-r-section h4{font-size:12px;color:#374151;margin:0 0 6px}
.bee-r-table{border-collapse:collapse;width:100%%;font-size:11px}
.bee-r-table th{background:#f3f4f6;text-align:left;padding:6px 8px;border-bottom:1px solid #e5e7eb}
.bee-r-table td{padding:5px 8px;border-bottom:1px solid #f0f0f0}
.bee-r-foot{margin-top:24px;color:#9ca3af;font-size:10px}
"""


def build_html(title, content_md, displays, question=None, settings=None, for_pdf=False):
	settings = settings or acc.get_settings()
	company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company") or ""
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
	brand = _brand(settings)
	palette = chart_palette(settings)
	body = frappe.utils.md_to_html(content_md or "") or ""
	sections = []
	for i, d in enumerate(displays or []):
		if not d or not d.get("rows"):
			continue
		svg = chart_svg(d, palette)
		heading = d.get("title") or d.get("doctype") or _("Data {0}").format(i + 1)
		sections.append(
			f'<div class="bee-r-section"><h4>{escape(str(heading))}</h4>{svg}{table_html(d, currency)}</div>'
		)
	head = (
		f'<div class="bee-r-head"><h1>{escape(title)}</h1>'
		f'<div class="bee-r-meta">{escape(company)}<br>{escape(frappe.utils.format_datetime(now_datetime()))}<br>'
		f"{escape(frappe.utils.get_fullname(frappe.session.user))}</div></div>"
	)
	q = f'<p style="color:#6b7280"><i>{escape(question)}</i></p>' if question else ""
	foot = f'<div class="bee-r-foot">{escape(settings.assistant_name or "Bee AI")} · {_("Generated from live ERPNext data")}</div>'
	html = f'{head}{q}<div class="bee-r-body">{body}</div>{"".join(sections)}{foot}'
	css = REPORT_CSS % {"brand": brand}
	return f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{escape(title)}</title><style>{css}</style></head><body>{html}</body></html>'


def html_to_pdf(html):
	"""Returns PDF bytes, or None if wkhtmltopdf is not available on this server."""
	try:
		from frappe.utils.pdf import get_pdf

		return get_pdf(html, {"page-size": "A4", "margin-top": "12mm", "margin-bottom": "12mm"})
	except Exception:
		frappe.log_error(title="Bee AI PDF", message=frappe.get_traceback())
		frappe.clear_last_message()
		return None


# ─────────────────────────────────────────────────────────────────────────────
# Whitelisted API
# ─────────────────────────────────────────────────────────────────────────────


def _require_reports():
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	if not access["allowed"] or not acc.feature_enabled("reports", access, settings):
		frappe.throw(_("Reports are not enabled for you."), frappe.PermissionError)
	return settings


def _message_meta(message):
	row = frappe.db.get_value("Bee Chat Message", message, ["session", "content", "data_json", "role"], as_dict=True)
	if not row or row.role != "assistant":
		frappe.throw(_("Message not found."))
	if frappe.db.get_value("Bee Chat Session", row.session, "owner") != frappe.session.user:
		frappe.throw(_("Not your conversation."), frappe.PermissionError)
	meta = json.loads(row.data_json) if row.data_json else {}
	if isinstance(meta, list):
		meta = {}
	question = frappe.db.get_value(
		"Bee Chat Message",
		{"session": row.session, "role": "user", "creation": ["<=", frappe.db.get_value("Bee Chat Message", message, "creation")]},
		"content",
		order_by="creation desc",
	)
	return row, meta, question


def _displays(meta):
	displays = meta.get("displays") or ([meta["display"]] if meta.get("display") else [])
	return [d for d in displays if d and d.get("type") == "table"]


@frappe.whitelist(methods=["POST"])
def save_report(message, title=None):
	settings = _require_reports()
	row, meta, question = _message_meta(message)
	title = (title or question or _("Report")).strip()[:140]
	doc = frappe.get_doc(
		{
			"doctype": "Bee AI Report",
			"title": title,
			"question": question,
			"source_message": message,
			"content": row.content,
			"displays_json": json.dumps(_displays(meta), default=str),
		}
	).insert(ignore_permissions=True)
	return {"name": doc.name, "url": doc.get_url(), "pdf": f"/api/method/bee_ai.reports.download?name={doc.name}"}


@frappe.whitelist()
def download(name=None, message=None):
	"""PDF of a saved report (name) or straight from a chat answer (message). Falls back to HTML if PDF is unavailable."""
	settings = _require_reports()
	if name:
		doc = frappe.get_doc("Bee AI Report", name)
		doc.check_permission("read")
		title, content, displays, question = doc.title, doc.content, json.loads(doc.displays_json or "[]"), doc.question
	elif message:
		row, meta, question = _message_meta(message)
		title, content, displays = (question or _("Report"))[:140], row.content, _displays(meta)
	else:
		frappe.throw(_("Nothing to download."))
	html = build_html(title, content, displays, question=question, settings=settings, for_pdf=True)
	pdf = html_to_pdf(html)
	filename = frappe.scrub(title)[:60] or "bee_ai_report"
	if pdf:
		frappe.local.response.filename = f"{filename}.pdf"
		frappe.local.response.filecontent = pdf
		frappe.local.response.type = "pdf"
	else:
		frappe.local.response.filename = f"{filename}.html"
		frappe.local.response.filecontent = html
		frappe.local.response.type = "download"


@frappe.whitelist()
def preview(name):
	doc = frappe.get_doc("Bee AI Report", name)
	doc.check_permission("read")
	return build_html(doc.title, doc.content, json.loads(doc.displays_json or "[]"), question=doc.question)
