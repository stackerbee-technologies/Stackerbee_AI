"""Who may use Bee AI, how much, and which DocTypes it may read or write. All driven by Bee AI Settings."""

import frappe
from frappe.utils import cint, nowdate

# DocTypes Bee AI never touches unless an admin lists them explicitly in DocType Rules.
BLOCKED_MODULES = {"Core", "Integrations", "Email", "Custom", "Bee Ai", "Website"}
ALWAYS_BLOCKED = {
	"Bee AI Settings",
	"Bee Chat Session",
	"Bee Chat Message",
	"Bee AI Usage Log",
	"User",
	"Has Role",
	"Session Default",
	"OAuth Client",
	"OAuth Bearer Token",
	"Social Login Key",
	"Email Account",
	"Integration Request",
	"Access Log",
	"Version",
	"Error Log",
}
# These stay blocked even if listed: they hold credentials.
NEVER_ALLOWED = {"Bee AI Settings", "OAuth Bearer Token", "OAuth Client", "Social Login Key", "Email Account"}


def get_settings():
	return frappe.get_cached_doc("Bee AI Settings")


def _user_roles(user):
	return set(frappe.get_roles(user))


def get_user_access(user=None, settings=None):
	"""Return what this user may do with Bee AI.

	Rules (from Bee AI Settings > Access Rules):
	- Administrator and System Manager can always use it with every feature, so admins never lock themselves out.
	- If the Access Rules table is empty, every desk user may use it read-only (with reports) at the default daily limit.
	- Otherwise a user needs at least one listed role. Permissions are combined across the user's matching rows:
	  any row allowing a feature allows it; the highest daily limit wins (0 = unlimited).
	Site-wide feature switches in Bee AI Settings are applied on top (see feature_enabled).
	"""
	user = user or frappe.session.user
	settings = settings or get_settings()
	access = {
		"allowed": False,
		"reason": "",
		"daily_limit": cint(settings.default_daily_limit),
		"can_write": False,
		"can_voice": True,
		"can_reports": True,
		"can_notify": False,
		"can_customize": False,
		"can_upload": True,
		"can_zoho": True,
	}

	if not cint(settings.enabled):
		access["reason"] = f"{settings.assistant_name or 'Bee AI'} is turned off by your administrator."
		return access

	if user == "Guest" or frappe.db.get_value("User", user, "user_type") != "System User":
		access["reason"] = "Bee AI is available to desk users only."
		return access

	roles = _user_roles(user)
	rules = settings.get("access_rules") or []
	is_admin = user == "Administrator" or "System Manager" in roles

	if is_admin:
		access.update(can_write=True, can_notify=True, can_customize=True, can_upload=True, can_zoho=True)

	if not rules:
		access["allowed"] = True
		return access

	matching = [r for r in rules if r.role in roles]
	if not matching:
		if is_admin:
			access["allowed"] = True
			return access
		access["reason"] = "Your role does not have access to Bee AI. Ask your administrator."
		return access

	limits = [cint(r.daily_limit) for r in matching]
	access.update(
		allowed=True,
		daily_limit=0 if 0 in limits else max(limits),
		can_write=is_admin or any(cint(r.allow_write) for r in matching),
		can_voice=any(cint(r.allow_voice) for r in matching),
		can_reports=any(cint(r.allow_reports) for r in matching),
		can_notify=is_admin or any(cint(r.allow_notifications) for r in matching),
		can_customize=is_admin or any(cint(r.allow_customization) for r in matching),
		# Rows saved before this column existed have no value: treat them as allowed, like the column default.
		can_upload=is_admin or any(r.get("allow_upload") is None or cint(r.get("allow_upload")) for r in matching),
		can_zoho=is_admin or any(r.get("allow_zoho") is None or cint(r.get("allow_zoho")) for r in matching),
	)
	return access


def feature_enabled(feature, access, settings=None):
	"""Site switch AND the user's role permission."""
	settings = settings or get_settings()
	checks = {
		"reports": ("enable_reports", "can_reports"),
		"predictions": ("enable_predictions", None),
		"documents": ("enable_document_generation", "can_reports"),
		"notifications": ("enable_notifications", "can_notify"),
		"alerts": ("enable_alerts", "can_notify"),
		"customization": ("enable_customization", "can_customize"),
		"uploads": ("enable_file_upload", "can_upload"),
	}
	setting, perm = checks[feature]
	if not cint(settings.get(setting)):
		return False
	return bool(access.get(perm)) if perm else True


def get_usage_today(user=None):
	user = user or frappe.session.user
	row = frappe.db.get_value(
		"Bee AI Usage Log", {"user": user, "date": nowdate()}, ["name", "queries"], as_dict=True
	)
	return row


def remaining_queries(access, user=None):
	"""None = unlimited."""
	limit = cint(access.get("daily_limit"))
	if not limit:
		return None
	row = get_usage_today(user)
	used = cint(row.queries) if row else 0
	return max(limit - used, 0)


def record_usage(prompt_tokens=0, completion_tokens=0, count_query=True, user=None):
	user = user or frappe.session.user
	row = get_usage_today(user)
	if row:
		frappe.db.sql(
			"""UPDATE `tabBee AI Usage Log`
			SET queries = queries + %s, prompt_tokens = prompt_tokens + %s,
				completion_tokens = completion_tokens + %s,
				total_tokens = total_tokens + %s
			WHERE name = %s""",
			(1 if count_query else 0, prompt_tokens, completion_tokens, prompt_tokens + completion_tokens, row.name),
		)
	else:
		frappe.get_doc(
			{
				"doctype": "Bee AI Usage Log",
				"user": user,
				"date": nowdate(),
				"queries": 1 if count_query else 0,
				"prompt_tokens": prompt_tokens,
				"completion_tokens": completion_tokens,
				"total_tokens": prompt_tokens + completion_tokens,
			}
		).insert(ignore_permissions=True)


def _doctype_rules(settings):
	return {r.document_type: r for r in (settings.get("doctype_rules") or []) if r.document_type}


def can_read_doctype(doctype, settings=None, user=None):
	"""Bee AI-level gate. Frappe's own role/user permissions are applied on top by frappe.get_list."""
	settings = settings or get_settings()
	if doctype in NEVER_ALLOWED:
		return False
	rules = _doctype_rules(settings)
	rule = rules.get(doctype)
	if rule is not None:
		return bool(cint(rule.allow_read))
	if settings.data_access_mode == "Only DocTypes listed below":
		return False
	if doctype in ALWAYS_BLOCKED:
		return False
	module = frappe.db.get_value("DocType", doctype, "module")
	if module in BLOCKED_MODULES:
		return False
	return True


WRITE_ANY = "Any DocType the user's ERPNext role allows"
# What each action is called in Frappe permissions and in the DocType Permissions table.
_PTYPES = {"create": ("create", "allow_create", "Create"), "write": ("write", "allow_update", "Update"), "submit": ("submit", "allow_submit", "Submit")}


def write_any(access, settings=None):
	"""Write mode 'any DocType': no need to list each DocType, ERPNext role permissions decide."""
	settings = settings or get_settings()
	return bool(access.get("can_write")) and (settings.get("write_access_mode") or "") == WRITE_ANY


def _write_blocked(doctype):
	if doctype in NEVER_ALLOWED or doctype in ALWAYS_BLOCKED:
		return True
	meta = frappe.db.get_value("DocType", doctype, ["module", "istable", "issingle"], as_dict=True)
	return not meta or meta.module in BLOCKED_MODULES or cint(meta.istable) or cint(meta.issingle)


def write_denied_reason(doctype, ptype, access, settings=None):
	"""None when Bee AI may do this, else a plain sentence saying which setting stops it.
	ptype is 'create', 'write' (update) or 'submit'. ERPNext's own permission is checked too."""
	settings = settings or get_settings()
	frappe_ptype, column, label = _PTYPES[ptype]
	where = "Bee AI Settings > Access & Limits"
	if not access.get("can_write"):
		return f"Your role does not have Write ticked in {where} > Who Can Use Bee AI."
	if doctype in NEVER_ALLOWED:
		return f"{doctype} is never changed by the assistant."
	rule = _doctype_rules(settings).get(doctype)
	if rule is not None:
		if not cint(rule.get(column)):
			return f"{label} is not ticked for {doctype} in {where} > DocType Permissions."
	elif not write_any(access, settings):
		return f"{doctype} is not listed in {where} > DocType Permissions (add it and tick {label})."
	elif _write_blocked(doctype):
		return f"{doctype} is a system DocType; list it in {where} > DocType Permissions to allow it."
	if ptype == "submit" and not cint(frappe.get_meta(doctype).is_submittable):
		return f"{doctype} is not a submittable DocType."
	if not frappe.has_permission(doctype, frappe_ptype):
		return f"Your ERPNext role has no {label} permission on {doctype} (Role Permissions Manager)."
	return None


def can_write_doctype(doctype, ptype, access, settings=None):
	"""ptype is 'create', 'write' or 'submit'. Needs: role allows write AND the DocType is allowed for that action,
	either ticked in DocType Permissions or (write mode 'any DocType') allowed by the user's ERPNext role."""
	settings = settings or get_settings()
	if not access.get("can_write") or doctype in NEVER_ALLOWED:
		return False
	if ptype == "submit" and not cint(frappe.get_meta(doctype).is_submittable):
		return False
	rule = _doctype_rules(settings).get(doctype)
	if rule is not None:
		return bool(cint(rule.get(_PTYPES[ptype][1])))
	if not write_any(access, settings) or _write_blocked(doctype):
		return False
	return bool(frappe.has_permission(doctype, _PTYPES[ptype][0]))


def writable_doctypes(access, settings=None, ptype=None):
	"""DocTypes listed in DocType Permissions with Create/Update (or only `ptype`) ticked."""
	settings = settings or get_settings()
	if not access.get("can_write"):
		return []
	cols = [_PTYPES[ptype][1]] if ptype else ["allow_create", "allow_update", "allow_submit"]
	return [
		r.document_type
		for r in (settings.get("doctype_rules") or [])
		if r.document_type and any(cint(r.get(c)) for c in cols) and r.document_type not in NEVER_ALLOWED
	]
