"""Zoho OAuth 2.0: the admin clicks Connect in Bee AI Settings, signs in at Zoho and allows access once.

Bee AI keeps only the refresh token (encrypted Password field). Access tokens last one hour; a new one is
fetched when needed and kept in the cache. No Zoho password is ever stored.
"""

import secrets
from urllib.parse import urlencode

import frappe
import requests
from frappe.utils import cint, get_url, now_datetime

from bee_ai.engine import access as acc

# Settings label -> (accounts server, API domain). Zoho also returns both after sign-in; those win when present.
DATA_CENTERS = {
	"India (zoho.in)": ("https://accounts.zoho.in", "https://www.zohoapis.in"),
	"United States (zoho.com)": ("https://accounts.zoho.com", "https://www.zohoapis.com"),
	"Europe (zoho.eu)": ("https://accounts.zoho.eu", "https://www.zohoapis.eu"),
	"Australia (zoho.com.au)": ("https://accounts.zoho.com.au", "https://www.zohoapis.com.au"),
	"Japan (zoho.jp)": ("https://accounts.zoho.jp", "https://www.zohoapis.jp"),
	"Canada (zohocloud.ca)": ("https://accounts.zohocloud.ca", "https://www.zohoapis.ca"),
	"Saudi Arabia (zoho.sa)": ("https://accounts.zoho.sa", "https://www.zohoapis.sa"),
	"China (zoho.com.cn)": ("https://accounts.zoho.com.cn", "https://www.zohoapis.com.cn"),
}
DEFAULT_DC = "India (zoho.in)"

# Read-only scopes per product. An admin can replace them with Settings > Zoho > OAuth Scopes.
SCOPES = {
	"books": [
		f"ZohoBooks.{m}.READ"
		for m in (
			"settings", "contacts", "invoices", "estimates", "salesorders", "purchaseorders", "bills",
			"customerpayments", "vendorpayments", "creditnotes", "expenses", "projects", "banking", "accountants",
		)
	],
	"crm": ["ZohoCRM.modules.READ", "ZohoCRM.settings.READ", "ZohoCRM.coql.READ", "ZohoCRM.org.READ", "ZohoCRM.users.READ"],
	"inventory": [
		f"ZohoInventory.{m}.READ"
		for m in (
			"settings", "contacts", "items", "compositeitems", "inventoryadjustments", "transferorders", "salesorders",
			"packages", "shipmentorders", "invoices", "customerpayments", "salesreturns", "creditnotes",
			"purchaseorders", "purchasereceives", "bills",
		)
	],
}
PRODUCT_SWITCH = {"books": "enable_zoho_books", "crm": "enable_zoho_crm", "inventory": "enable_zoho_inventory"}
TOKEN_CACHE_KEY = "bee_ai:zoho_access_token"
STATE_PREFIX = "bee_ai:zoho_oauth_state:"


class ZohoAuthError(Exception):
	pass


def redirect_url():
	return get_url("/api/method/bee_ai.connectors.zoho.auth.callback")


def servers(settings):
	"""(accounts server, API domain) for this site, preferring what Zoho told us at sign-in."""
	accounts, api = DATA_CENTERS.get(settings.get("zoho_data_center") or DEFAULT_DC, DATA_CENTERS[DEFAULT_DC])
	return (settings.get("zoho_accounts_server") or accounts).rstrip("/"), (settings.get("zoho_api_domain") or api).rstrip("/")


def enabled_products(settings):
	if not cint(settings.get("enable_zoho")):
		return []
	return [p for p, field in PRODUCT_SWITCH.items() if cint(settings.get(field))]


def requested_scopes(settings):
	custom = (settings.get("zoho_scopes") or "").replace("\n", ",")
	custom = [s.strip() for s in custom.split(",") if s.strip()]
	if custom:
		return custom
	products = enabled_products(settings) or list(PRODUCT_SWITCH)
	return [s for p in products for s in SCOPES[p]]


def _password(settings, field):
	try:
		return settings.get_password(field, raise_exception=False) or ""
	except Exception:
		return ""


def is_connected(settings):
	return bool(_password(settings, "zoho_refresh_token"))


# ─────────────────────────────────────────────────────────────────────────────
# Connect / callback / disconnect (Settings page buttons)
# ─────────────────────────────────────────────────────────────────────────────


@frappe.whitelist()
def get_redirect_url():
	frappe.only_for("System Manager")
	return redirect_url()


@frappe.whitelist()
def get_authorize_url():
	frappe.only_for("System Manager")
	settings = frappe.get_doc("Bee AI Settings")
	if not cint(settings.enable_zoho):
		frappe.throw("Tick Enable Zoho Connector and save first.")
	client_secret = _password(settings, "zoho_client_secret")
	if not settings.zoho_client_id or not client_secret:
		frappe.throw("Enter the Zoho Client ID and Client Secret and save first.")
	if not enabled_products(settings) and not settings.get("zoho_scopes"):
		frappe.throw("Tick at least one Zoho product (Books, CRM or Inventory) and save first.")

	state = secrets.token_urlsafe(24)
	frappe.cache().set_value(STATE_PREFIX + state, frappe.session.user, expires_in_sec=900)
	# Always sign in at the chosen region first; Zoho sends the right one back if the account lives elsewhere.
	accounts = DATA_CENTERS.get(settings.zoho_data_center or DEFAULT_DC, DATA_CENTERS[DEFAULT_DC])[0]
	params = {
		"scope": ",".join(requested_scopes(settings)),
		"client_id": settings.zoho_client_id.strip(),
		"response_type": "code",
		"access_type": "offline",
		"prompt": "consent",
		"redirect_uri": redirect_url(),
		"state": state,
	}
	return f"{accounts}/oauth/v2/auth?{urlencode(params)}"


@frappe.whitelist(methods=["GET"])
def callback(code=None, state=None, error=None, **kwargs):
	"""Zoho sends the admin's browser back here after they click Accept."""
	user = frappe.cache().get_value(STATE_PREFIX + (state or "")) if state else None
	if not user or user != frappe.session.user:
		return _back("This Zoho sign-in link has expired or was opened in another login. Click Connect Zoho again.", False)
	frappe.cache().delete_value(STATE_PREFIX + state)
	frappe.only_for("System Manager")
	if error or not code:
		return _back(f"Zoho did not allow access ({error or 'no code'}).", False)

	settings = frappe.get_doc("Bee AI Settings")
	accounts = (kwargs.get("accounts-server") or "").rstrip("/")
	if not accounts.startswith("https://accounts.") or not _is_zoho_host(accounts):
		accounts = DATA_CENTERS.get(settings.zoho_data_center or DEFAULT_DC, DATA_CENTERS[DEFAULT_DC])[0]
	try:
		data = _token_request(
			accounts,
			{
				"grant_type": "authorization_code",
				"client_id": settings.zoho_client_id.strip(),
				"client_secret": _password(settings, "zoho_client_secret"),
				"redirect_uri": redirect_url(),
				"code": code,
			},
		)
	except ZohoAuthError as e:
		return _back(str(e), False)
	if not data.get("refresh_token"):
		return _back("Zoho did not return a refresh token. Remove Bee AI from Zoho's Connected Apps and connect again.", False)

	settings.zoho_refresh_token = data["refresh_token"]
	settings.zoho_accounts_server = accounts
	api = (data.get("api_domain") or "").rstrip("/")
	settings.zoho_api_domain = api if _is_zoho_host(api) else DATA_CENTERS.get(settings.zoho_data_center or DEFAULT_DC, DATA_CENTERS[DEFAULT_DC])[1]
	settings.zoho_connected_as = f"Connected by {frappe.session.user} on {now_datetime().strftime('%Y-%m-%d %H:%M')}"
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)
	_cache_token(data)
	frappe.db.commit()
	_pick_single_organizations()
	return _back("Zoho connected.", True)


@frappe.whitelist(methods=["POST"])
def disconnect():
	frappe.only_for("System Manager")
	settings = frappe.get_doc("Bee AI Settings")
	token = _password(settings, "zoho_refresh_token")
	if token:
		accounts, _api = servers(settings)
		try:
			requests.post(f"{accounts}/oauth/v2/token/revoke", params={"token": token}, timeout=15)
		except Exception:
			pass
	settings.zoho_refresh_token = ""
	settings.zoho_connected_as = ""
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)
	frappe.cache().delete_value(TOKEN_CACHE_KEY)
	return {"ok": True}


@frappe.whitelist()
def list_organizations(product):
	"""Organizations the connected Zoho user can see in Books or Inventory, for the picker on the Settings page."""
	frappe.only_for("System Manager")
	from bee_ai.connectors.zoho import client

	if product not in ("books", "inventory"):
		frappe.throw("Pick books or inventory.")
	data = client.request(product, "organizations", org=False)
	return [{"id": str(o.get("organization_id")), "name": o.get("name")} for o in data.get("organizations") or []]


@frappe.whitelist(methods=["POST"])
def set_organization(product, organization_id, organization_name=None):
	frappe.only_for("System Manager")
	if product not in ("books", "inventory"):
		frappe.throw("Pick books or inventory.")
	frappe.db.set_single_value("Bee AI Settings", {f"zoho_{product}_org": organization_id, f"zoho_{product}_org_name": organization_name or ""})
	frappe.clear_document_cache("Bee AI Settings", "Bee AI Settings")
	return {"ok": True}


@frappe.whitelist()
def test_connection():
	"""Settings page button: one small call per ticked product."""
	frappe.only_for("System Manager")
	from bee_ai.connectors.zoho import client

	settings = frappe.get_doc("Bee AI Settings")
	if not is_connected(settings):
		return {"ok": False, "message": "Not connected yet. Click Connect Zoho."}
	lines, ok = [], True
	for product in enabled_products(settings):
		try:
			if product == "crm":
				data = client.request("crm", "org")
				name = ((data.get("org") or [{}])[0]).get("company_name") or "OK"
			else:
				if not settings.get(f"zoho_{product}_org"):
					raise client.ZohoError("no organization chosen. Click Choose Organization.")
				client.request(product, "contacts", params={"per_page": 1})
				name = settings.get(f"zoho_{product}_org_name") or settings.get(f"zoho_{product}_org")
			lines.append(f"{client.PRODUCT_LABELS[product]}: connected ({name})")
		except Exception as e:
			ok = False
			lines.append(f"{client.PRODUCT_LABELS[product]}: {e}")
	if not lines:
		return {"ok": False, "message": "Tick at least one Zoho product."}
	return {"ok": ok, "message": "\n".join(lines)}


# ─────────────────────────────────────────────────────────────────────────────
# Access tokens
# ─────────────────────────────────────────────────────────────────────────────


def access_token(settings=None, force_refresh=False):
	if not force_refresh:
		token = frappe.cache().get_value(TOKEN_CACHE_KEY)
		if token:
			return token
	settings = settings or acc.get_settings()
	refresh = _password(settings, "zoho_refresh_token")
	if not refresh:
		raise ZohoAuthError("Zoho is not connected. An administrator must click Connect Zoho in Bee AI Settings.")
	accounts, _api = servers(settings)
	data = _token_request(
		accounts,
		{
			"grant_type": "refresh_token",
			"client_id": (settings.zoho_client_id or "").strip(),
			"client_secret": _password(settings, "zoho_client_secret"),
			"refresh_token": refresh,
		},
	)
	_cache_token(data)
	return data["access_token"]


def _cache_token(data):
	if data.get("access_token"):
		# Refresh a little early so a token never expires in the middle of a question.
		ttl = max(cint(data.get("expires_in") or 3600) - 300, 60)
		frappe.cache().set_value(TOKEN_CACHE_KEY, data["access_token"], expires_in_sec=ttl)


def _token_request(accounts, payload):
	try:
		r = requests.post(f"{accounts}/oauth/v2/token", data=payload, timeout=20)
		data = r.json()
	except Exception as e:
		raise ZohoAuthError(f"Could not reach Zoho sign-in server: {str(e)[:120]}")
	if data.get("error") or not data.get("access_token"):
		err = data.get("error") or f"HTTP {r.status_code}"
		hint = {
			"invalid_client": "Client ID/Secret is wrong, or the Data Center does not match your Zoho account.",
			"invalid_code": "The sign-in code expired. Click Connect Zoho again.",
			"invalid_redirect_uri": "The Redirect URL in Zoho API Console must match the one shown in Bee AI Settings.",
		}.get(err, "")
		raise ZohoAuthError(f"Zoho sign-in failed: {err}. {hint}".strip())
	return data


def _is_zoho_host(url):
	from urllib.parse import urlparse

	host = urlparse(url or "").hostname or ""
	return any(host == d or host.endswith("." + d) for d in ("zoho.in", "zoho.com", "zoho.eu", "zoho.com.au", "zoho.jp", "zohocloud.ca", "zoho.sa", "zoho.com.cn", "zohoapis.in", "zohoapis.com", "zohoapis.eu", "zohoapis.com.au", "zohoapis.jp", "zohoapis.ca", "zohoapis.sa", "zohoapis.com.cn"))


def _pick_single_organizations():
	"""Right after connecting: if the Zoho user has exactly one organization, choose it so nothing else is needed."""
	settings = frappe.get_doc("Bee AI Settings")
	for product in ("books", "inventory"):
		if product not in enabled_products(settings) or settings.get(f"zoho_{product}_org"):
			continue
		try:
			orgs = list_organizations(product)
		except Exception:
			continue
		if len(orgs) == 1:
			set_organization(product, orgs[0]["id"], orgs[0]["name"])


def _back(message, ok):
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = "/app/bee-ai-settings?" + urlencode({"zoho": "connected" if ok else "failed", "zoho_message": message[:300]})
