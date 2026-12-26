"""Offline answers: common data questions answered without any AI model, for when the AI is out of quota or down
(or always, if the administrator chooses so in Bee AI Settings > Backup & Offline).

A question is matched to a Bee AI Intent by its words, then its dates ("is mahine", "last week") and the names in it
(customers, items...) are read, the intent's lookup runs through the same tools the AI uses (so each user's
permissions apply), and the answer is written from the intent's template. Nothing is guessed: a question that is not
understood, or needs real reasoning ("why", "suggest", "create"), gets an honest reply with questions that do work."""

import difflib
import json
import re

import frappe
from frappe.utils import add_days, add_months, cint, flt, fmt_money, formatdate, get_first_day, get_last_day, getdate, nowdate

from bee_ai.engine import tools

DEVANAGARI = "ऀ-ॿ"
WORD = rf"[\w{DEVANAGARI}]"
B = rf"(?<!{WORD})"
E = rf"(?!{WORD})"

# Spellings people use for the same word, evened out on both sides before matching.
SPELLING = {
	"jyada": "zyada", "jada": "zyada", "zada": "zyada", "ziada": "zyada", "jyda": "zyada", "zyda": "zyada",
	"kitni": "kitna", "kitne": "kitna", "kitane": "kitna", "ketna": "kitna",
	"mahina": "mahine", "mhine": "mahine", "maheene": "mahine", "mahinay": "mahine", "mahino": "mahine",
	"sal": "saal", "saal": "saal", "hafta": "hafte", "hafton": "hafte", "hapte": "hafte",
	"pichla": "pichle", "pichli": "pichle", "pichhle": "pichle", "pichhla": "pichle", "picchle": "pichle", "pichele": "pichle",
	"khareed": "kharid", "kharida": "kharid", "kharidi": "kharid", "khareedi": "kharid", "kharidari": "kharid", "khareeda": "kharid",
	"baki": "baaki", "bakki": "baaki", "udhar": "udhaar", "bakaaya": "bakaya",
	"grahk": "grahak", "graahak": "grahak", "maal": "maal", "mal": "maal", "samaan": "saman", "saamaan": "saman", "saaman": "saman",
	"btao": "batao", "bataao": "batao", "dikhaao": "dikhao", "dikhaw": "dikhao",
	"customers": "customer", "suppliers": "supplier", "items": "item", "products": "product", "invoices": "invoice", "bills": "bill",
	"orders": "order", "payments": "payment", "employees": "employee", "quotations": "quotation", "leads": "lead",
	"isme": "is", "iss": "is", "es": "is", "aj": "aaj", "abhi": "abhi",
	"mein": "me", "mai": "me", "mei": "me",
	"vaale": "wale", "vale": "wale", "wali": "wale", "wala": "wale", "waale": "wale",
}

STOPWORDS = set(
	"""the a an of for in on at to by from with and or me ka ki ke ko hai hain h he tha thi the kya kitna batao bata
	bataiye btaiye dikhao dikha dikhaiye show tell give get find what whats which is are was were how much many total our
	my mera meri mere hamara hamari hamare humara humare apna apni apne please pls plz abhi now se tak wale hua hui hue
	huye huyi list all sab sabhi saare sare de dijiye karo kro kar ho hota hoti us ye yeh vo woh wo jo kaun kaunsa kon
	konsa kaunse konse amount value number figure details detail report data info information current overall ab ji
	sir hello hi bhai can could you i we us do does did our have has had there their this that these those its it
	rs rupees rupee inr par pe liye lie wise gaye gaya gayi raha rahe rahi rha rhi hoga hogi hain hu hun hoon
	की का के है हैं में से को कितना कितनी कितने क्या बताओ बताइए दिखाओ हुई हुआ हुए था थी कुल हमारे मेरे""".split()
)

# Words that mean the question needs real understanding or a change, which only the AI can do.
NEEDS_AI = set(
	"""why kyu kyon kyun kyoon reason wajah karan explain samjhao samjha suggest suggestion advice salah sujhav should
	predict prediction forecast anuman andaza improve badhaye badhao increase create banao bana make add update delete
	cancel submit send bhejo bhej write likho likh email mail remind compare comparison vs versus analyse analyze analysis
	insight insights summary summarize""".split()
)

HINGLISH = set(
	"""hai hain kya kitna batao dikhao mahine saal hafte aaj kal ka ki ke hua hui hue sabse kaun kaunsa kon konsa
	pichle ko se tak abhi bikri maal kharid baaki dena lena wale kar raha rahi tha thi hamare mere aaya diya gaya bane
	kaam bacha pada kaunse konse gaye gaya khatam""".split()
)

MONTHS = {
	"jan": 1, "january": 1, "janvari": 1, "feb": 2, "february": 2, "farvari": 2, "mar": 3, "march": 3, "apr": 4,
	"april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
	"september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

PERIOD_LABELS = {
	"today": ("today", "aaj"),
	"yesterday": ("yesterday", "kal"),
	"day_before": ("the day before yesterday", "parso"),
	"this_week": ("this week", "is hafte"),
	"last_week": ("last week", "pichle hafte"),
	"this_month": ("this month", "is mahine"),
	"last_month": ("last month", "pichle mahine"),
	"this_quarter": ("this quarter", "is quarter"),
	"last_quarter": ("last quarter", "pichle quarter"),
	"this_fy": ("this fiscal year", "is financial year"),
	"last_fy": ("last fiscal year", "pichle financial year"),
	"fy_to_date": ("this fiscal year so far", "is financial year me ab tak"),
	"all": ("so far", "ab tak"),
}

DEFAULT_PERIODS = {
	"Today": "today",
	"This Week": "this_week",
	"This Month": "this_month",
	"This Quarter": "this_quarter",
	"This Fiscal Year": "this_fy",
	"All Time": "all",
}

TEXT = {
	"no_match": (
		"AI is not available right now, and I could not match this question to one of the ready answers. Try one of these:",
		"AI abhi available nahi hai, aur ye sawaal ready answers me nahi mila. Inme se koi sawaal try karein:",
	),
	"no_match_always": (
		"I could not match this question to one of the ready answers. Try one of these:",
		"Ye sawaal ready answers me nahi mila. Inme se koi sawaal try karein:",
	),
	"needs_ai": (
		"This question needs the AI, which is not available right now. I can still answer common data questions like these:",
		"Is sawaal ke liye AI chahiye, jo abhi available nahi hai. Ye data wale sawaal main abhi bhi bata sakta hoon:",
	),
	"needs_ai_always": (
		"This question needs the AI, which is switched off. I can answer common data questions like these:",
		"Is sawaal ke liye AI chahiye, jo band hai. Ye data wale sawaal main bata sakta hoon:",
	),
	"did_you_mean": ("Did you mean one of these?", "Kya aapka matlab inme se koi hai?"),
	"which_name": ("Which {label} did you mean?", "Kaunsa {label}?"),
	"name_not_found": (
		"I could not find \"{words}\" in {labels}. Please check the spelling or use the full name.",
		"\"{words}\" naam ka {labels} nahi mila. Spelling check karke poora naam likhein.",
	),
	"empty": ("No matching records found{for} {period}.", "{period}{for} koi record nahi mila."),
	"failed": ("I could not read this data: {error}", "Ye data nahi padh paya: {error}"),
	"default_period": ("No period was given, so this is for {period}.", "Period nahi bataya, isliye {period} ka data hai."),
	"dates": ("Period: {start} to {end}.", "Period: {start} se {end}."),
	"ignored": ("Words I did not use: {words}.", "Ye words samajh nahi aaye: {words}."),
	"one_row": ("{label}{for}: {top_value}.", "{label}{for}: {top_value}."),
}


# ─────────────────────────────────────────────────────────────────────────────
# Text helpers
# ─────────────────────────────────────────────────────────────────────────────


def canon(text):
	"""Lower case, no punctuation, common spelling variants evened out."""
	text = (text or "").lower().replace("₹", " ").replace("'", "")
	text = re.sub(rf"[^\w{DEVANAGARI}\s-]", " ", text)
	text = re.sub(r"(?<!\w)-|-(?!\w)", " ", text)
	return " ".join(SPELLING.get(t, t) for t in text.split())


def _phrases(text):
	"""'a, b c, d' -> [["a"], ["b", "c"], ["d"]] (each phrase split into canonical words)."""
	out = []
	for part in re.split(r"[,\n]", text or ""):
		words = canon(part).split()
		if words:
			out.append(words)
	return out


def _word_hit(token, word):
	return token == word or (len(word) >= 3 and token.startswith(word))


def _find(tokens, phrase, taken=()):
	"""Positions of the first occurrence of phrase in tokens (not overlapping taken positions), or None."""
	n = len(phrase)
	for i in range(len(tokens) - n + 1):
		span = range(i, i + n)
		if any(p in taken for p in span):
			continue
		if all(_word_hit(tokens[i + k], phrase[k]) for k in range(n)):
			return set(span)
	return None


def _split(text, lang):
	"""'English | Hinglish' -> the side for this language."""
	parts = [p.strip() for p in (text or "").split("|")]
	if len(parts) > 1 and lang == "hi" and parts[1]:
		return parts[1]
	return parts[0]


def _lang(question, settings):
	setting = settings.get("answer_language") or "Same as the question"
	if setting == "English":
		return "en"
	if setting in ("Hindi", "Hinglish"):
		return "hi"
	if re.search(f"[{DEVANAGARI}]", question):
		return "hi"
	return "hi" if set(canon(question).split()) & HINGLISH else "en"


def _t(key, lang, **values):
	text = TEXT[key][1 if lang == "hi" else 0]
	return _fill(text, values)


def _fill(template, values):
	text = re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), "") if values.get(m.group(1)) is not None else ""), template or "")
	text = re.sub(r"\s+([.,:)])", r"\1", " ".join(text.split()))
	return text[:1].upper() + text[1:]


# ─────────────────────────────────────────────────────────────────────────────
# Dates
# ─────────────────────────────────────────────────────────────────────────────


def _fiscal_year(date=None):
	try:
		from erpnext.accounts.utils import get_fiscal_year

		fy = get_fiscal_year(date or nowdate(), as_dict=True)
		return getdate(fy.year_start_date), getdate(fy.year_end_date)
	except Exception:
		d = getdate(date or nowdate())
		return getdate(f"{d.year}-01-01"), getdate(f"{d.year}-12-31")


def _quarter(d):
	start = getdate(f"{d.year}-{((d.month - 1) // 3) * 3 + 1:02d}-01")
	return start, get_last_day(add_months(start, 2))


def period_range(key, today=None):
	"""(from, to) for a named period, or (None, None) for all time."""
	today = getdate(today or nowdate())
	if key == "today":
		return today, today
	if key == "yesterday":
		d = add_days(today, -1)
		return getdate(d), getdate(d)
	if key == "day_before":
		d = add_days(today, -2)
		return getdate(d), getdate(d)
	if key == "this_week":
		start = add_days(today, -today.weekday())
		return getdate(start), today
	if key == "last_week":
		start = add_days(today, -today.weekday() - 7)
		return getdate(start), getdate(add_days(start, 6))
	if key == "this_month":
		return get_first_day(today), today
	if key == "last_month":
		d = add_months(today, -1)
		return get_first_day(d), get_last_day(d)
	if key == "this_quarter":
		return _quarter(today)[0], today
	if key == "last_quarter":
		return _quarter(add_months(_quarter(today)[0], -3))
	if key == "this_fy":
		return _fiscal_year(today)
	if key == "fy_to_date":
		return _fiscal_year(today)[0], today
	if key == "last_fy":
		start = _fiscal_year(today)[0]
		return _fiscal_year(add_days(start, -1))
	return None, None


def _date_rules():
	last = r"(?:last|past|pichle|previous|पिछले)"
	this = r"(?:this|is|current|chalu|इस)"
	n = r"(\d{1,3})"
	months = "|".join(sorted((m for m in MONTHS if m != "may"), key=len, reverse=True))
	return [
		(rf"{last}\s+{n}\s+(days?|din|दिन)", "last_n_days"),
		(rf"{last}\s+{n}\s+(weeks?|hafte|हफ्ते)", "last_n_weeks"),
		(rf"{last}\s+{n}\s+(months?|mahine|महीने)", "last_n_months"),
		(r"(?:aaj|abhi|ab)\s+tak|till\s+date|to\s+date|so\s+far|year\s+to\s+date|ytd|अब\s+तक", "fy_to_date"),
		(r"all\s+time|lifetime|shuru\s+se|शुरू\s+से", "all"),
		(r"day\s+before\s+yesterday|parso|परसों", "day_before"),
		(r"today|aaj|आज", "today"),
		(r"yesterday|kal|कल", "yesterday"),
		(rf"{this}\s+(?:week|hafte|हफ्ते)", "this_week"),
		(rf"{last}\s+(?:week|hafte|हफ्ते)", "last_week"),
		(rf"{this}\s+(?:month|mahine|महीने)|month\s+to\s+date|mtd", "this_month"),
		(rf"{last}\s+(?:month|mahine|महीने)", "last_month"),
		(rf"{this}\s+(?:quarter|timahi)", "this_quarter"),
		(rf"{last}\s+(?:quarter|timahi)", "last_quarter"),
		(rf"{this}\s+(?:financial\s+year|fiscal\s+year|fy|year|saal|साल|वर्ष)", "this_fy"),
		(rf"{last}\s+(?:financial\s+year|fiscal\s+year|fy|year|saal|साल|वर्ष)", "last_fy"),
		(r"(?:fy\s*)?(20\d{2})\s*-\s*(\d{2,4})", "fy_named"),
		(rf"({months}|may(?=\s+20\d{{2}}))(?:\s+(20\d{{2}}))?", "month"),
		(r"(?:in\s+|year\s+)?(20\d{2})", "year"),
	]


def parse_period(text, today=None):
	"""Find a date range in canonical text. Returns (period dict or None, text with the date words removed)."""
	today = getdate(today or nowdate())
	for pattern, kind in _date_rules():
		m = re.search(B + "(?:" + pattern + ")" + E, text)
		if not m:
			continue
		rest = (text[: m.start()] + " " + text[m.end() :]).strip()
		if kind.startswith("last_n_"):
			count = max(cint(m.group(1)), 1)
			unit = kind.split("_")[-1]
			start = {
				"days": add_days(today, -(count - 1)),
				"weeks": add_days(today, -(count * 7 - 1)),
				"months": add_days(add_months(today, -count), 1),
			}[unit]
			en = {"days": "days", "weeks": "weeks", "months": "months"}[unit]
			hi = {"days": "din", "weeks": "hafte", "months": "mahine"}[unit]
			return {"from": getdate(start), "to": today, "en": f"in the last {count} {en}", "hi": f"pichle {count} {hi} me"}, rest
		if kind == "fy_named":
			first = cint(m.group(1))
			start, end = _fiscal_year(f"{first}-12-31")
			return {"from": start, "to": end, "en": f"in fiscal year {m.group(1)}-{m.group(2)}", "hi": f"financial year {m.group(1)}-{m.group(2)} me"}, rest
		if kind == "month":
			month = MONTHS[m.group(1)]
			year = cint(m.group(2)) or (today.year if month <= today.month else today.year - 1)
			start = getdate(f"{year}-{month:02d}-01")
			label = start.strftime("%B %Y")
			return {"from": start, "to": get_last_day(start), "en": f"in {label}", "hi": f"{label} me"}, rest
		if kind == "year":
			year = cint(m.group(1))
			return {"from": getdate(f"{year}-01-01"), "to": getdate(f"{year}-12-31"), "en": f"in {year}", "hi": f"{year} me"}, rest
		start, end = period_range(kind, today)
		en, hi = PERIOD_LABELS[kind]
		return {"from": start, "to": end, "en": en, "hi": hi, "key": kind}, rest
	return None, text


def _named_period(key, today=None):
	start, end = period_range(key, today)
	en, hi = PERIOD_LABELS[key]
	return {"from": start, "to": end, "en": en, "hi": hi, "key": key}


# ─────────────────────────────────────────────────────────────────────────────
# Intents
# ─────────────────────────────────────────────────────────────────────────────


def load_intents():
	cache_key = "bee_ai:offline_intents"
	rows = frappe.cache().get_value(cache_key)
	if rows is None:
		rows = frappe.get_all("Bee AI Intent", filters={"enabled": 1}, fields=["*"], order_by="priority desc, title asc")
		rows = [dict(r) for r in rows]
		frappe.cache().set_value(cache_key, rows, expires_in_sec=600)
	out = []
	for r in rows:
		r = frappe._dict(r)
		r.groups = [_phrases(line) for line in (r.keywords or "").splitlines() if _phrases(line)]
		r.optional_words = _phrases(r.optional_words)
		r.exclude = _phrases(r.exclude_words)
		if r.groups:
			out.append(r)
	return out


def clear_cache(*args, **kwargs):
	frappe.cache().delete_value("bee_ai:offline_intents")


def _match_intent(intent, tokens):
	"""Positions taken by the intent's words, or None when a required group is missing or an excluded word is present."""
	if any(_find(tokens, p) is not None for p in intent.exclude):
		return None
	taken, groups = set(), 0
	for group in intent.groups:
		hit = None
		for phrase in sorted(group, key=len, reverse=True):
			hit = _find(tokens, phrase, taken)
			if hit:
				break
		if not hit:
			return None
		taken |= hit
		groups += 1
	# Words of the required groups can appear more than once ("sales ... sale"); take them all.
	for phrase in [p for g in intent.groups for p in g] + intent.optional_words:
		while True:
			hit = _find(tokens, phrase, taken)
			if not hit:
				break
			taken |= hit
	return taken


def _partial_score(intent, tokens):
	return sum(1 for g in intent.groups if any(_find(tokens, p) for p in g))


# ─────────────────────────────────────────────────────────────────────────────
# Names (customers, items, suppliers...)
# ─────────────────────────────────────────────────────────────────────────────


def _link_target(doctype, ref):
	"""'customer' or 'Sales Invoice Item.item_code' -> (filter field, linked DocType, label)."""
	if "." in ref:
		child, field = ref.rsplit(".", 1)
		df = frappe.get_meta(child).get_field(field)
	else:
		df = frappe.get_meta(doctype).get_field(ref)
	if not df or df.fieldtype != "Link":
		return None
	return ref, df.options, (df.options or "").lower()


def _candidates(link_doctype):
	"""[(name, title)] of records of link_doctype that this user can read, cached for 10 minutes."""
	key = f"bee_ai:offline_names:{frappe.session.user}:{link_doctype}"
	rows = frappe.cache().get_value(key)
	if rows is None:
		meta = frappe.get_meta(link_doctype)
		title = meta.title_field if meta.title_field and meta.title_field != "name" and meta.get_field(meta.title_field) else None
		fields = ["name"] + ([title] if title else [])
		filters = {"disabled": 0} if meta.get_field("disabled") else {}
		try:
			data = frappe.get_list(link_doctype, fields=fields, filters=filters, limit_page_length=5000, order_by="modified desc")
		except Exception:
			frappe.clear_last_message()
			data = []
		rows = [[d.name, (d.get(title) or "") if title else ""] for d in data]
		frappe.cache().set_value(key, rows, expires_in_sec=600)
	return rows


def _name_score(ngram, form):
	if not form:
		return 0
	if ngram == form:
		return 1.0
	if len(ngram) >= 3 and (form.startswith(ngram + " ") or form.startswith(ngram + "-")):
		return 0.9
	if len(ngram) >= 4 and form[0] == ngram[0]:
		head = " ".join(form.split()[: len(ngram.split())])
		ratio = max(difflib.SequenceMatcher(None, ngram, form).ratio(), difflib.SequenceMatcher(None, ngram, head).ratio())
		if ratio >= 0.88:
			return round(ratio * 0.85, 3)
	return 0


def _match_names(targets, tokens, free):
	"""Find names among the free (unexplained) positions.
	Returns (matches [(field, value, label)], used positions, ambiguous {label, field, options, span} or None)."""
	matches, used = [], set()
	runs, run = [], []
	for i in range(len(tokens)):
		if i in free:
			run.append(i)
		elif run:
			runs.append(run)
			run = []
	if run:
		runs.append(run)

	for run in runs:
		start = 0
		while start < len(run):
			best = None
			for size in range(min(len(run) - start, 6), 0, -1):
				span = run[start : start + size]
				ngram = " ".join(tokens[i] for i in span)
				if len(ngram) < 2 or ngram.isdigit():
					continue
				for field, link_doctype, label in targets:
					scored = []
					for name, title in _candidates(link_doctype):
						score = max(_name_score(ngram, canon(name)), _name_score(ngram, canon(title)))
						if score:
							scored.append((score, name, title))
					if not scored:
						continue
					top = max(s[0] for s in scored)
					options = []
					for s in sorted(scored, key=lambda s: -s[0]):
						if s[0] == top and s[1] not in [o[0] for o in options]:
							options.append((s[1], s[2]))
					if best is None or (top, size) > (best["score"], len(best["span"])):
						best = {"score": top, "span": span, "field": field, "label": label, "options": options}
				if best and len(best["span"]) == size:
					break
			if not best:
				start += 1
				continue
			if len(best["options"]) > 1:
				return matches, used, {**best, "options": best["options"][:4]}
			name, title = best["options"][0]
			matches.append((best["field"], name, title or name))
			used |= set(best["span"])
			start += len(best["span"])
	return matches, used, None


# ─────────────────────────────────────────────────────────────────────────────
# Running an intent
# ─────────────────────────────────────────────────────────────────────────────


def _currency():
	company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
	return currency or frappe.defaults.get_global_default("currency") or None


def _field_type(doctype, ref):
	if not ref:
		return "Int"
	dt, field = ref.rsplit(".", 1) if "." in ref else (doctype, ref)
	df = frappe.get_meta(dt).get_field(field)
	return df.fieldtype if df else "Float"


def _fmt(value, fieldtype):
	value = flt(value)
	if fieldtype == "Currency":
		return fmt_money(value, precision=0 if value.is_integer() or abs(value) >= 1000 else 2, currency=_currency())
	if fieldtype == "Int" or value.is_integer():
		return fmt_money(value, precision=0)
	return fmt_money(value, precision=2)


def _fmt_cell(value, column):
	if value in (None, ""):
		return ""
	if column.get("fieldtype") in ("Currency", "Float", "Int", "Percent"):
		return _fmt(value, column.get("fieldtype"))
	if column.get("fieldtype") == "Date":
		return formatdate(value)
	return str(value)[:60]


def _filters(intent, period, names):
	raw = intent.filters
	try:
		flt_list = json.loads(raw) if raw else []
	except ValueError:
		flt_list = []
	if isinstance(flt_list, dict):
		flt_list = [[k, "=", v] for k, v in flt_list.items()]
	values = {"user": frappe.session.user, "today": nowdate()}
	flt_list = json.loads(_fill_json(json.dumps(flt_list), values))
	if period and period.get("from") and intent.date_field:
		flt_list.append([intent.date_field, "between", [str(period["from"]), str(period["to"])]])
	for field, value, _title in names:
		flt_list.append([field, "=", value])
	return flt_list


def _fill_json(text, values):
	return re.sub(r"\{(user|today)\}", lambda m: values[m.group(1)], text)


def _run(ctx, intent, period, names, limit):
	"""Run the intent's lookup. Returns (values for the template, display or None, error text or None)."""
	doctype = intent.document_type
	flt_list = _filters(intent, period, names)
	kind = intent.result_type or "Total"
	value_field = (intent.value_field or "").strip()
	vtype = _field_type(doctype, value_field)
	limit = limit or cint(intent.row_limit) or 10

	if kind == "Records":
		fields = [f.strip() for f in (intent.list_fields or "").split(",") if f.strip()] or None
		args = {"doctype": doctype, "fields": fields, "filters": flt_list, "order_by": intent.order_by or None, "limit": limit}
		res = tools.execute(ctx, "list_records", args)
	else:
		metrics = [{"fn": "sum", "field": value_field}] if value_field else []
		if kind == "Total":
			metrics.append({"fn": "count"})
		elif not metrics:
			metrics = [{"fn": "count"}]
		args = {"doctype": doctype, "metrics": metrics, "filters": flt_list}
		if kind == "Top List":
			args.update(group_by=[intent.group_by], limit=limit)
		if kind == "Trend":
			args["period"] = {"unit": intent.trend_unit or "month", "field": intent.date_field or None}
		res = tools.execute(ctx, "aggregate", args)

	if res.text.startswith("ERROR"):
		return None, None, res.text[6:].strip(), args
	data = json.loads(res.text)
	rows = data.get("rows") if isinstance(data, dict) else data
	rows = rows or []
	display = res.display
	values = {"rows": len(rows)}

	if kind == "Total":
		row = rows[0] if rows else {}
		count = cint(row.get("count"))
		values["count"] = _fmt(count, "Int")
		values["value"] = _fmt(row.get(f"sum_{value_field.rsplit('.', 1)[-1]}") if value_field else count, vtype if value_field else "Int")
		values["empty"] = not count
		display = None
	elif kind == "Records":
		columns = (display or {}).get("columns") or []
		all_rows = (display or {}).get("rows") or rows
		count = cint(data.get("total_matching")) or cint(data.get("row_count")) or len(all_rows)
		values["count"] = _fmt(count, "Int")
		values["rows"] = len(all_rows)
		first, second = (columns + [{}, {}])[:2]
		shown = []
		for r in all_rows[:3]:
			label = _fmt_cell(r.get(first.get("key")), first)
			extra = _fmt_cell(r.get(second.get("key")), second) if second.get("key") else ""
			shown.append(f"{label} ({extra})" if extra else label)
		values["list"] = ", ".join(shown)
		values["empty"] = not all_rows
	else:
		all_rows = (display or {}).get("rows") or rows
		columns = (display or {}).get("columns") or []
		chart = (display or {}).get("chart") or {}
		value_key = (chart.get("value_keys") or [None])[0]
		label_key = (chart.get("label_keys") or [None])[0]
		vcol = next((c for c in columns if c.get("key") == value_key), {"fieldtype": vtype})
		lcol = next((c for c in columns if c.get("key") == label_key), {})
		values["empty"] = not all_rows
		values["label"] = vcol.get("label") or intent.title
		if all_rows and kind == "Top List":
			top = all_rows[0]
			values["top_name"] = _fmt_cell(top.get(label_key), lcol)
			values["top_value"] = _fmt_cell(top.get(value_key), vcol)
			values["list"] = ", ".join(f"{_fmt_cell(r.get(label_key), lcol)} ({_fmt_cell(r.get(value_key), vcol)})" for r in all_rows[:3])
		elif all_rows:
			latest = all_rows[-1]
			best = max(all_rows, key=lambda r: flt(r.get(value_key)))
			values.update(
				latest_period=latest.get("period"),
				latest_value=_fmt_cell(latest.get(value_key), vcol),
				best_period=best.get("period"),
				best_value=_fmt_cell(best.get(value_key), vcol),
			)
	return values, display, None, args


# ─────────────────────────────────────────────────────────────────────────────
# Answering
# ─────────────────────────────────────────────────────────────────────────────


def _examples(intents, lang, tokens=None, skip=None, n=3):
	scored = []
	for i, intent in enumerate(intents):
		if not intent.example_question or (skip and intent.name in skip):
			continue
		score = _partial_score(intent, tokens) if tokens else 0
		scored.append((-score, i, _split(intent.example_question, lang)))
	scored.sort()
	out = []
	for _s, _i, text in scored:
		if text not in out:
			out.append(text)
		if len(out) >= n:
			break
	return out


def _result(answer, suggestions=None, displays=None, trace=None, matched=False, intent=None):
	return {
		"answer": answer,
		"suggestions": suggestions or [],
		"displays": displays or [],
		"action": None,
		"usage": {"prompt_tokens": 0, "completion_tokens": 0},
		"trace": trace or [],
		"model": "Offline",
		"offline": True,
		"offline_matched": matched,
		"offline_intent": intent,
	}


def answer(question, settings, access, ai_error=None, always=False):
	"""Answer without AI. Always returns a result dict (an honest 'cannot answer' reply when nothing matches)."""
	lang = _lang(question, settings)
	show_suggestions = cint(settings.show_suggestions) if settings.get("show_suggestions") is not None else 1
	intents = load_intents()
	strict = (settings.get("offline_strictness") or "Normal") == "Strict"

	def reply(key, suggestions, **values):
		custom = (settings.get("offline_no_match_message") or "").strip() if key.startswith("no_match") else ""
		return _result(_split(custom, lang) if custom else _t(key, lang, **values), suggestions)

	text = canon(question)
	period, rest = parse_period(text)
	tokens = rest.split()
	nomatch_key = "no_match_always" if always else "no_match"

	if set(tokens) & NEEDS_AI:
		return reply("needs_ai_always" if always else "needs_ai", _examples(intents, lang, tokens))

	candidates = []
	for intent in intents:
		taken = _match_intent(intent, tokens)
		if taken is None:
			continue
		free = {i for i in range(len(tokens)) if i not in taken and tokens[i] not in STOPWORDS}
		limit = None
		for i in sorted(free):
			if tokens[i].isdigit() and intent.result_type in ("Top List", "Records") and 1 <= cint(tokens[i]) <= 100:
				limit = cint(tokens[i])
				free.discard(i)
				break
		candidates.append({"intent": intent, "taken": taken, "free": free, "limit": limit})
	if not candidates:
		return reply(nomatch_key, _examples(intents, lang, tokens))

	# Names first for intents that take them, so the leftover words are known before ranking.
	ctx = tools.ToolContext(settings, access)
	ctx.question = question
	for c in candidates:
		c["names"], c["ambiguous"], c["not_found"] = [], None, []
		targets = [t for t in (_link_target(c["intent"].document_type, ref.strip()) for ref in (c["intent"].name_fields or "").split(",") if ref.strip()) if t]
		c["targets"] = targets
		if targets and c["free"]:
			names, used, ambiguous = _match_names(targets, tokens, c["free"])
			c["names"], c["ambiguous"] = names, ambiguous
			c["free"] = c["free"] - used - (set(ambiguous["span"]) if ambiguous else set())
		if cint(c["intent"].requires_name) and not c["names"] and not c["ambiguous"]:
			c["skip"] = True

	candidates = [c for c in candidates if not c.get("skip")]
	if not candidates:
		return reply(nomatch_key, _examples(intents, lang, tokens))

	def rank(c):
		return (len(c["intent"].groups), -len(c["free"]), len(c["names"]), cint(c["intent"].priority), len(c["taken"]))

	candidates.sort(key=rank, reverse=True)
	best = candidates[0]
	runner_up = candidates[1] if len(candidates) > 1 else None
	if runner_up and rank(runner_up)[:4] == rank(best)[:4] and runner_up["intent"].name != best["intent"].name:
		tied = [c["intent"] for c in candidates if rank(c)[:4] == rank(best)[:4]]
		return reply("did_you_mean", [_split(i.example_question, lang) for i in tied if i.example_question][:3])

	intent = best["intent"]
	if best["ambiguous"]:
		amb = best["ambiguous"]
		phrase = " ".join(tokens[i] for i in amb["span"])
		options = [question.lower().replace(phrase, o[1] or o[0]) if phrase in question.lower() else f"{question} {o[1] or o[0]}" for o in amb["options"]]
		return reply("which_name", options, label=amb["label"])

	free_words = [tokens[i] for i in sorted(best["free"])]
	if free_words and best["targets"]:
		labels = " / ".join(sorted({t[2] for t in best["targets"]}))
		return reply("name_not_found", _examples(intents, lang, tokens) if show_suggestions else [], words=" ".join(free_words), labels=labels)
	if free_words and (strict or len(free_words) > 2):
		return reply(nomatch_key, _examples(intents, lang, tokens))

	used_default = False
	if not period:
		key = DEFAULT_PERIODS.get(intent.default_period or "All Time", "all")
		period = _named_period(key)
		used_default = key != "all"
	if period.get("key") == "all":
		period = dict(period, **{"from": None, "to": None})

	values, display, error, args = _run(ctx, intent, period if intent.date_field else None, best["names"], best["limit"])
	trace = [{"tool": "Offline", "args": {"intent": intent.title, "doctype": intent.document_type}, "ok": not error}]
	if error:
		return _result(_t("failed", lang, error=error), trace=trace, intent=intent.name)

	names = ", ".join(n[2] for n in best["names"])
	period_label = period[lang] if intent.date_field else ""
	values.update(period=period_label, names=names)
	values["for"] = (f" for {names}" if lang == "en" else f" ({names})") if names else ""

	if values.get("empty"):
		text_out = _t("empty", lang, **values)
	elif intent.result_type == "Top List" and best["names"] and values.get("rows") == 1:
		text_out = _t("one_row", lang, **values)
	else:
		template = intent.answer_template_hinglish if lang == "hi" and intent.answer_template_hinglish else intent.answer_template
		if values.get("rows", 0) <= 1:
			# "Top 1: X (5)" only repeats the first sentence.
			template = re.sub(r"\s*(Top \{rows\}: )?\{list\}\.?", "", template or "")
		text_out = _fill(template or "{value}", values)

	notes = []
	if intent.date_field and period.get("from"):
		if used_default:
			notes.append(_t("default_period", lang, period=period[lang]))
		notes.append(_t("dates", lang, start=formatdate(period["from"]), end=formatdate(period["to"])))
	if free_words:
		notes.append(_t("ignored", lang, words=", ".join(free_words)))
	if notes:
		text_out += "\n\n_" + " ".join(notes) + "_"

	suggestions = [_split(line, lang) for line in (intent.suggestions or "").splitlines() if line.strip()][:3] if show_suggestions else []
	trace[0]["args"].update({k: v for k, v in args.items() if k in ("metrics", "group_by", "filters", "limit")})
	return _result(text_out, suggestions, [display] if display else [], trace, matched=True, intent=intent.name)
