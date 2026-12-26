"""Data for the Bee AI Dashboard page (System Managers only)."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate


def _range(days):
	days = min(max(cint(days) or 30, 1), 365)
	return days, add_days(nowdate(), -(days - 1))


@frappe.whitelist()
def get_data(days=30):
	frappe.only_for("System Manager")
	days, start = _range(days)
	settings = frappe.get_cached_doc("Bee AI Settings")

	usage = frappe.db.sql(
		"""select date, sum(queries) q, sum(prompt_tokens) p, sum(completion_tokens) c, count(distinct user) u
		from `tabBee AI Usage Log` where date >= %s group by date order by date""",
		start,
		as_dict=True,
	)
	by_date = {str(r.date): r for r in usage}
	series = []
	for i in range(days):
		d = str(add_days(start, i))
		r = by_date.get(d)
		series.append({"date": d, "questions": cint(r.q) if r else 0, "tokens": cint(r.p) + cint(r.c) if r else 0})

	totals = frappe.db.sql(
		"""select coalesce(sum(queries),0) q, coalesce(sum(prompt_tokens),0) p, coalesce(sum(completion_tokens),0) c,
		count(distinct user) u from `tabBee AI Usage Log` where date >= %s""",
		start,
		as_dict=True,
	)[0]
	cost = flt(totals.p) / 1e6 * flt(settings.get("price_input_per_million")) + flt(totals.c) / 1e6 * flt(
		settings.get("price_output_per_million")
	)

	status_counts = dict(
		frappe.db.sql(
			"select status, count(*) from `tabBee AI Audit Log` where creation >= %s group by status", start
		)
	)
	avg_seconds = frappe.db.sql(
		"select avg(seconds) from `tabBee AI Audit Log` where creation >= %s and status = 'Answered'", start
	)[0][0]
	reactions = dict(
		frappe.db.sql(
			"""select user_reaction, count(*) from `tabBee Chat Message`
			where creation >= %s and user_reaction in ('thumbsup', 'thumbsdown') group by user_reaction""",
			start,
		)
	)

	top_users = frappe.db.sql(
		"""select user, sum(queries) questions, sum(prompt_tokens + completion_tokens) tokens
		from `tabBee AI Usage Log` where date >= %s group by user order by questions desc limit 10""",
		start,
		as_dict=True,
	)
	for r in top_users:
		r["full_name"] = frappe.utils.get_fullname(r.user)

	top_questions = frappe.db.sql(
		"""select lower(trim(question)) question, count(*) times, count(distinct user) users
		from `tabBee AI Audit Log` where creation >= %s and status in ('Answered', 'From Cache')
		group by lower(trim(question)) order by times desc limit 10""",
		start,
		as_dict=True,
	)
	failed = frappe.get_all(
		"Bee AI Audit Log",
		filters={"creation": [">=", start], "status": "Error"},
		fields=["name", "user", "question", "error", "creation"],
		order_by="creation desc",
		limit_page_length=20,
	)

	answered = cint(status_counts.get("Answered")) + cint(status_counts.get("From Cache"))
	return {
		"days": days,
		"kpis": {
			"questions": cint(totals.q),
			"users": cint(totals.u),
			"prompt_tokens": cint(totals.p),
			"completion_tokens": cint(totals.c),
			"cost": round(cost, 2),
			"currency": settings.get("price_currency") or "USD",
			"has_price": bool(flt(settings.get("price_input_per_million")) or flt(settings.get("price_output_per_million"))),
			"errors": cint(status_counts.get("Error")),
			"cache_hits": cint(status_counts.get("From Cache")),
			"cache_rate": round(100 * cint(status_counts.get("From Cache")) / answered) if answered else 0,
			"avg_seconds": round(flt(avg_seconds), 1),
			"thumbs_up": cint(reactions.get("thumbsup")),
			"thumbs_down": cint(reactions.get("thumbsdown")),
			"audit_on": bool(answered or status_counts),
		},
		"series": series,
		"top_users": top_users,
		"top_questions": top_questions,
		"failed": failed,
		"feedback": get_feedback(),
		"rules": settings.get("answer_rules") or "",
	}


@frappe.whitelist()
def get_feedback(status="Open", limit=30):
	frappe.only_for("System Manager")
	rows = frappe.get_all(
		"Bee Chat Message",
		filters={"user_reaction": "thumbsdown", "feedback_status": status or "Open"},
		fields=["name", "session", "content", "feedback_note", "owner", "creation"],
		order_by="creation desc",
		limit_page_length=min(cint(limit) or 30, 100),
	)
	for r in rows:
		r["question"] = frappe.db.get_value(
			"Bee Chat Message",
			{"session": r.session, "role": "user", "creation": ["<=", r.creation]},
			"content",
			order_by="creation desc",
		)
		r["answer"] = (r.pop("content") or "")[:600]
		r["user"] = frappe.db.get_value("Bee Chat Session", r.session, "owner")
		r["full_name"] = frappe.utils.get_fullname(r["user"])
	return rows


@frappe.whitelist(methods=["POST"])
def set_feedback_status(message, status):
	frappe.only_for("System Manager")
	if status not in ("Open", "Fixed", "Ignored"):
		frappe.throw(_("Invalid status"))
	frappe.db.set_value("Bee Chat Message", message, "feedback_status", status)
	return True


@frappe.whitelist(methods=["POST"])
def add_rule(rule, message=None):
	"""Append a correction to Answer Rules (sent with every question) and close the feedback it came from."""
	frappe.only_for("System Manager")
	rule = " ".join((rule or "").split())[:300]
	if not rule:
		frappe.throw(_("Write the rule first."))
	settings = frappe.get_doc("Bee AI Settings")
	lines = [line for line in (settings.answer_rules or "").splitlines() if line.strip()]
	if rule not in lines:
		lines.append(rule)
	settings.answer_rules = "\n".join(lines)
	settings.flags.ignore_mandatory = True
	settings.save()
	if message:
		frappe.db.set_value("Bee Chat Message", message, "feedback_status", "Fixed")
	return settings.answer_rules
