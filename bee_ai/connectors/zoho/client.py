"""HTTP calls to Zoho Books, CRM and Inventory: region, organization, token refresh, retries, paging and a short cache."""

import hashlib
import json
import time

import frappe
import requests
from frappe.utils import cint

from bee_ai.connectors.zoho import auth
from bee_ai.engine import access as acc

PRODUCT_LABELS = {"books": "Zoho Books", "crm": "Zoho CRM", "inventory": "Zoho Inventory"}
BASE_PATHS = {"books": "/books/v3", "crm": "/crm/v7", "inventory": "/inventory/v1"}
PAGE_SIZE = 200
TIMEOUT = 25
CACHE_SECONDS = 120

_session = requests.Session()


class ZohoError(Exception):
	pass


def request(product, path, params=None, method="GET", json_body=None, org=True, settings=None, use_cache=True):
	settings = settings or acc.get_settings()
	_accounts, api = auth.servers(settings)
	params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
	if org and product in ("books", "inventory"):
		org_id = settings.get(f"zoho_{product}_org")
		if not org_id:
			raise ZohoError(f"{PRODUCT_LABELS[product]} organization is not chosen yet. An administrator must click Choose Organization in Bee AI Settings > Zoho.")
		params["organization_id"] = org_id
	url = f"{api}{BASE_PATHS[product]}/{path.lstrip('/')}"

	key = None
	if use_cache and (method == "GET" or path == "coql"):
		raw = json.dumps([url, sorted(params.items()), json_body], default=str)
		key = "bee_ai:zoho_resp:" + hashlib.md5(raw.encode()).hexdigest()
		cached = frappe.cache().get_value(key)
		if cached is not None:
			return cached

	data = _send(method, url, params, json_body, settings)
	if key:
		frappe.cache().set_value(key, data, expires_in_sec=CACHE_SECONDS)
	return data


def _send(method, url, params, json_body, settings):
	refreshed = False
	for attempt in range(3):
		try:
			token = auth.access_token(settings, force_refresh=refreshed)
		except auth.ZohoAuthError as e:
			raise ZohoError(str(e))
		try:
			r = _session.request(
				method, url, params=params, json=json_body, timeout=TIMEOUT,
				headers={"Authorization": f"Zoho-oauthtoken {token}"},
			)
		except requests.RequestException as e:
			if attempt < 2:
				time.sleep(1)
				continue
			raise ZohoError(f"could not reach Zoho ({str(e)[:100]})")

		if r.status_code == 204:
			return {}
		if r.status_code == 401 and not refreshed:
			# Token expired or was revoked early: get a new one once.
			refreshed = True
			continue
		if r.status_code == 429 or r.status_code >= 500:
			if attempt < 2:
				time.sleep(2 * (attempt + 1))
				continue
			raise ZohoError("Zoho is busy (too many requests). Please try again in a minute.")
		try:
			data = r.json()
		except ValueError:
			raise ZohoError(f"Zoho returned HTTP {r.status_code}")
		_raise_for_error(r.status_code, data)
		return data
	raise ZohoError("Zoho did not accept the sign-in. An administrator should click Connect Zoho again.")


def _raise_for_error(status, data):
	if not isinstance(data, dict):
		return
	# Books / Inventory: {"code": 0, "message": "success", ...}; anything else is an error.
	code = data.get("code")
	if isinstance(code, int) and code != 0:
		raise ZohoError(f"Zoho: {data.get('message') or code}")
	# CRM: {"code": "INVALID_QUERY", "message": "...", "details": {...}, "status": "error"}
	if data.get("status") == "error" or (status >= 400 and isinstance(code, str)):
		details = data.get("details") or {}
		extra = f" ({', '.join(f'{k}: {v}' for k, v in details.items())[:160]})" if isinstance(details, dict) and details else ""
		raise ZohoError(f"Zoho: {data.get('message') or code}{extra}")
	if status >= 400:
		raise ZohoError(f"Zoho returned HTTP {status}")


def fetch(product, path, list_key, params=None, max_records=None, settings=None):
	"""All rows of a list endpoint, page by page, up to max_records. Returns (rows, more_left)."""
	settings = settings or acc.get_settings()
	max_records = max(cint(max_records) or cint(settings.get("zoho_max_records")) or 2000, 1)
	rows, page = [], 1
	while True:
		p = dict(params or {}, page=page, per_page=min(PAGE_SIZE, max_records))
		data = request(product, path, p, settings=settings)
		batch = data.get(list_key) if isinstance(data, dict) else None
		if batch is None and isinstance(data, dict):
			batch = data.get("data") or []
		rows.extend(batch or [])
		more = has_more(product, data)
		if not more or not batch:
			return rows[:max_records], bool(more) and len(rows) >= max_records
		if len(rows) >= max_records:
			return rows[:max_records], True
		page += 1


def has_more(product, data):
	if not isinstance(data, dict):
		return False
	if product == "crm":
		return bool((data.get("info") or {}).get("more_records"))
	return bool((data.get("page_context") or {}).get("has_more_page"))


def coql(query, settings=None):
	"""Zoho CRM's SQL-like query. Returns (rows, more_left)."""
	data = request("crm", "coql", method="POST", json_body={"select_query": query}, settings=settings)
	return (data or {}).get("data") or [], has_more("crm", data)
