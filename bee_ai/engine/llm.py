"""Thin client for any OpenAI-compatible chat completions endpoint (OpenRouter, OpenAI, Groq, Azure, local)."""

import json
import re
import time

import frappe
import requests
from frappe.utils import cint, flt

DEFAULT_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-4o-mini"


class LLMError(Exception):
	"""switch: another AI provider may answer where this one failed. cooldown: seconds to skip this provider."""

	def __init__(self, message, switch=False, cooldown=0):
		super().__init__(message)
		self.switch = switch
		self.cooldown = cooldown


class ToolCallRejected(LLMError):
	"""The provider refused the model's tool call (Groq: tool_use_failed). The agent tells the model and lets it retry."""

	def __init__(self, detail):
		super().__init__("The AI made a mistake while looking up data. Please try again.")
		self.detail = detail


class _StreamBroken(Exception):
	pass


# Models that think before answering. They need room for that thinking, or the answer is cut off empty.
REASONING_MODELS = re.compile(r"gpt-oss|(^|/)o[1-9]|gpt-5|deepseek-r1|reasoner", re.I)


# One connection per worker, reused across the rounds of a question (saves a TLS handshake per call).
_session = None


def _http():
	global _session
	if _session is None:
		_session = requests.Session()
	return _session


def _is_gemini(settings):
	return "generativelanguage.googleapis.com" in (settings.chatbot_endpoint or "") or "gemini" in (settings.chatbot_model or "").lower()


def _reasoning_effort(settings):
	"""Value for the OpenAI-compatible reasoning_effort parameter, or None to leave the model's default."""
	level = (settings.get("reasoning_effort") or "Auto").strip()
	if level == "Auto":
		# Gemini, gpt-oss, o-series and GPT-5 think at length by default, which is slow and can use up
		# the whole answer budget. Low keeps them accurate and quick.
		return "low" if _is_gemini(settings) or REASONING_MODELS.search(settings.chatbot_model or "") else None
	return {"Off": "none"}.get(level, level.lower())


def _unsupported_cache_key(settings, model=None):
	return f"bee_ai:no_reasoning_param:{settings.chatbot_endpoint}:{model or settings.chatbot_model}"


def get_api_key(settings):
	"""API key is read from the Password field, then site_config (bee_ai_api_key). Never from code."""
	if isinstance(settings, Provider):
		return settings.api_key
	key = None
	try:
		key = settings.get_password("chatbot_api_key", raise_exception=False)
	except Exception:
		key = None
	return (key or frappe.conf.get("bee_ai_api_key") or "").strip()


def get_endpoint(settings):
	url = (settings.chatbot_endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
	if not url.endswith("/chat/completions"):
		url = url + "/chat/completions"
	return url


RETRYABLE = {429, 500, 502, 503, 504}
RETRY_WAITS = (1.5, 4)  # seconds before the 2nd and 3rd try on a busy model


def _is_tool_failure(code, detail):
	text = f"{code} {detail}".lower()
	return "tool_use_failed" in text or "tool call validation" in text or "failed to call a function" in text


def _error_detail(res):
	"""Provider error text. Gemini wraps the error in a list, OpenAI-style APIs do not."""
	try:
		data = res.json()
		if isinstance(data, list) and data:
			data = data[0]
		err = data.get("error") if isinstance(data, dict) else None
		if isinstance(err, dict):
			return str(err.get("message") or "")
		return str(err or "")
	except Exception:
		return res.text[:300]


def _busy_key(settings, model):
	return f"bee_ai:model_busy:{settings.chatbot_endpoint}:{model}"


class Provider:
	"""Bee AI Settings seen through one AI provider: its endpoint, model and key replace the main ones."""

	def __init__(self, settings, label, endpoint, model, api_key, fallback=None):
		self._settings = settings
		self._values = {"chatbot_endpoint": endpoint, "chatbot_model": model, "fallback_model": fallback or ""}
		self.label = label
		self.api_key = api_key

	def __getattr__(self, name):
		values = self.__dict__.get("_values") or {}
		if name in values:
			return values[name]
		return getattr(self.__dict__["_settings"], name)

	def get(self, name, *args, **kwargs):
		if name in self._values:
			return self._values[name]
		return self._settings.get(name, *args, **kwargs)


LOCAL_HOSTS = re.compile(r"//(localhost|127\.|0\.0\.0\.0|10\.|192\.168\.|host\.docker\.internal|ollama)", re.I)


def get_providers(settings):
	"""The main AI (API Model section) first, then the Backup AI Providers in table order. Rows without a key are skipped,
	except local servers such as Ollama, which need none."""
	out = []
	key = get_api_key(settings)
	if key:
		out.append(Provider(settings, "Main", settings.chatbot_endpoint or DEFAULT_ENDPOINT, (settings.chatbot_model or DEFAULT_MODEL).strip(), key, settings.get("fallback_model")))
	for row in settings.get("ai_providers") or []:
		endpoint, model = (row.endpoint or "").strip(), (row.model or "").strip()
		if not cint(row.enabled) or not endpoint or not model:
			continue
		try:
			row_key = row.get_password("api_key", raise_exception=False)
		except Exception:
			row_key = None
		row_key = (row_key or "").strip() or ("local" if LOCAL_HOSTS.search(endpoint) else "")
		if row_key:
			out.append(Provider(settings, (row.provider_name or "").strip() or model, endpoint, model, row_key))
	return out


def _down_key(provider):
	return f"bee_ai:provider_down:{provider.label}:{provider.chatbot_endpoint}:{provider.chatbot_model}"


def clear_down_providers():
	frappe.cache().delete_keys("bee_ai:provider_down:")


def chat(messages, settings, tools=None, max_tokens=None, tool_choice="auto", timeout=None, on_delta=None):
	"""Call the model once. Returns {"message": {...}, "usage": {...}, "seconds": float, "model": str, "provider": str}.
	With Backup AI Providers set up, a provider whose key is rejected, out of quota or down is skipped for a while
	and the next one answers. See _chat_one for the other arguments."""
	providers = get_providers(settings)
	if not providers:
		raise LLMError("AI is not configured. Ask your administrator to add the API key in Bee AI Settings.", switch=True)
	failover = settings.get("enable_provider_failover")
	if failover is not None and not cint(failover):
		providers = providers[:1]
	cache = frappe.cache()
	ready = [p for p in providers if not cache.get_value(_down_key(p), expires=True)]
	if not ready:
		reason = cache.get_value(_down_key(providers[0]), expires=True) or ""
		raise LLMError(f"AI is unavailable right now. {reason}".strip(), switch=True)

	started = time.monotonic()
	error = None
	for i, provider in enumerate(ready):
		left = None if timeout is None else timeout - (time.monotonic() - started)
		if i and left is not None and left < 8:
			break
		try:
			res = _chat_one(messages, provider, tools, max_tokens, tool_choice, left, on_delta)
		except LLMError as e:
			if not e.switch:
				raise
			# A busy moment is not worth skipping the only AI there is; a used-up quota or a wrong key is.
			if e.cooldown and (len(providers) > 1 or e.cooldown > SHORT_COOLDOWN):
				cache.set_value(_down_key(provider), str(e), expires_in_sec=int(e.cooldown))
			if len(ready) > 1:
				frappe.logger("bee_ai").warning(f"AI provider {provider.label} failed ({e}); trying the next one")
			error = e
			continue
		res["provider"] = provider.label
		return res
	raise error


def _long_cooldown(settings):
	minutes = settings.get("provider_cooldown_minutes")
	return (30 if minutes is None else max(cint(minutes), 0)) * 60


SHORT_COOLDOWN = 120
QUOTA_WORDS = re.compile(r"quota|per day|daily|billing|credit|insufficient|balance|exhausted|payment|plan", re.I)


def _chat_one(messages, settings, tools=None, max_tokens=None, tool_choice="auto", timeout=None, on_delta=None):
	"""Call one provider's model once (settings is a Provider).
	timeout caps this call below the Request Timeout setting (used to keep the whole answer within its time budget).
	A busy model (429/5xx) is retried twice with a short wait, then the Fallback Model is tried if one is set.
	on_delta(text) streams the answer: it is called with each new piece of text as the model writes it."""
	api_key = get_api_key(settings)
	if not api_key:
		raise LLMError("AI is not configured. Ask your administrator to add the API key in Bee AI Settings.", switch=True)

	primary = (settings.chatbot_model or DEFAULT_MODEL).strip()
	fallback = (settings.get("fallback_model") or "").strip()
	models = [primary] + ([fallback] if fallback and fallback != primary else [])
	if len(models) > 1 and frappe.cache().get_value(_busy_key(settings, primary)):
		# The main model was overloaded a moment ago: go straight to the fallback for now.
		models.reverse()

	headers = {
		"Authorization": f"Bearer {api_key}",
		"Content-Type": "application/json",
		"HTTP-Referer": frappe.utils.get_url(),
		"X-Title": settings.assistant_name or "Bee AI",
	}
	limit = cint(settings.request_timeout) or 60
	if timeout:
		limit = max(min(limit, int(timeout)), 5)
	deadline = time.monotonic() + (timeout or limit)
	started = time.monotonic()

	res, model = None, primary
	for model in models:
		payload = _payload(settings, model, messages, tools, tool_choice, max_tokens)
		if on_delta:
			payload["stream"] = True
			payload["stream_options"] = {"include_usage": True}
		for attempt in range(len(RETRY_WAITS) + 1):
			res = _post(settings, headers, payload, max(min(limit, deadline - time.monotonic()), 5), model, len(messages))
			if res.status_code not in RETRYABLE:
				break
			wait = RETRY_WAITS[attempt] if attempt < len(RETRY_WAITS) else None
			if wait is None or time.monotonic() + wait + 5 > deadline:
				break
			time.sleep(wait)
		if res.status_code == 200:
			break
		if res.status_code in RETRYABLE and model == primary and len(models) > 1:
			frappe.cache().set_value(_busy_key(settings, primary), 1, expires_in_sec=120)
			continue
		break
	if res.status_code != 200:
		detail = _error_detail(res)
		if res.status_code == 400 and _is_tool_failure("", detail + " " + (res.text[:300] if hasattr(res, "text") else "")):
			frappe.log_error(title="Bee AI", message=f"Bee AI tool call rejected (model {model}): {detail}"[:1000])
			raise ToolCallRejected(detail)
		frappe.log_error(title="Bee AI", message=f"Bee AI API error {res.status_code} (model {model}): {detail}"[:1000])
		long = _long_cooldown(settings)
		if res.status_code in (401, 403):
			raise LLMError("The AI API key was rejected. Ask your administrator to check Bee AI Settings.", True, long)
		if res.status_code == 402:
			raise LLMError("The AI plan has run out of credit. Ask your administrator to check Bee AI Settings.", True, long)
		if res.status_code == 429:
			raise LLMError(
				"The AI service is busy or the usage limit of your AI plan was reached. Please try again in a minute.",
				True,
				long if QUOTA_WORDS.search(detail) else SHORT_COOLDOWN,
			)
		if res.status_code in RETRYABLE:
			hint = "" if fallback else " An administrator can set a Fallback Model in Bee AI Settings."
			raise LLMError(f"The AI model is overloaded right now. Please try again in a minute.{hint}", True, SHORT_COOLDOWN)
		if res.status_code == 404:
			raise LLMError(f"The AI model '{model}' was not found. Check the Model name in Bee AI Settings.", True, long)
		if tools and "tool" in detail.lower():
			raise LLMError("The selected AI model does not support tool calling. Choose another model in Bee AI Settings.", True, long)
		raise LLMError(f"The AI service returned an error ({res.status_code}). {detail[:160]}".strip(), True)

	if on_delta:
		sent = []

		def forward(piece):
			sent.append(piece)
			on_delta(piece)

		try:
			message, usage = _read_stream(res, forward)
		except _StreamBroken as e:
			if sent:
				raise LLMError("The AI service stopped in the middle of the answer. Please try again.")
			# Nothing shown yet: ask again without streaming, which some providers handle more reliably.
			frappe.logger("bee_ai").warning(f"Stream failed ({e}); retrying without streaming")
			return _chat_one(messages, settings, tools, max_tokens, tool_choice, max(deadline - time.monotonic(), 5), None)
		finish = usage.pop("_finish", None)
		if _cut_off_empty(message, finish) and _more_room(settings, max_tokens):
			return _chat_one(messages, settings, tools, 4096, tool_choice, max(deadline - time.monotonic(), 5), on_delta)
		return {
			"message": message,
			"usage": {"prompt_tokens": cint(usage.get("prompt_tokens")), "completion_tokens": cint(usage.get("completion_tokens"))},
			"seconds": round(time.monotonic() - started, 1),
			"model": model,
		}

	data = res.json()
	elapsed = time.monotonic() - started
	choices = data.get("choices") or []
	if not choices:
		frappe.log_error(title="Bee AI", message=f"Bee AI: empty response {str(data)[:500]}")
		raise LLMError("The AI service returned an empty response. Please try again.", switch=True)

	if _cut_off_empty(choices[0].get("message") or {}, choices[0].get("finish_reason")) and _more_room(settings, max_tokens):
		return _chat_one(messages, settings, tools, 4096, tool_choice, max(deadline - time.monotonic(), 5), None)
	usage = data.get("usage") or {}
	return {
		"message": choices[0].get("message") or {},
		"usage": {
			"prompt_tokens": cint(usage.get("prompt_tokens")),
			"completion_tokens": cint(usage.get("completion_tokens")),
		},
		"seconds": round(elapsed, 1),
		"model": model,
	}


def _read_stream(res, on_delta):
	"""Read a server-sent-events answer. Text pieces go to on_delta; tool calls are put back together."""
	content, calls, usage, finish = [], {}, {}, [None]
	try:
		# Read bytes and decode as UTF-8 ourselves: event streams often come without a charset, and requests
		# would then decode them as Latin-1, which turns Hindi text and quotes into garbage like "à¤®" and "Iâm".
		for line in res.iter_lines():
			raw = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
			if not raw or not raw.startswith("data:"):
				continue
			data = raw[5:].strip()
			if data == "[DONE]":
				break
			try:
				chunk = json.loads(data)
			except ValueError:
				continue
			if isinstance(chunk, list) and chunk:
				chunk = chunk[0]
			if not isinstance(chunk, dict):
				continue
			if chunk.get("error"):
				err = chunk["error"] if isinstance(chunk["error"], dict) else {"message": str(chunk["error"])}
				detail = str(err.get("message") or err)[:500]
				frappe.log_error(title="Bee AI", message=f"Bee AI stream error: {str(err)[:1000]}")
				if _is_tool_failure(err.get("code") or err.get("type"), detail):
					raise ToolCallRejected(detail)
				raise _StreamBroken(detail)
			if chunk.get("usage"):
				usage = chunk["usage"]
			for choice in chunk.get("choices") or []:
				if choice.get("finish_reason"):
					finish[0] = choice["finish_reason"]
				delta = choice.get("delta") or {}
				if delta.get("content"):
					content.append(delta["content"])
					on_delta(delta["content"])
				for tc in delta.get("tool_calls") or []:
					call = calls.setdefault(tc.get("index", len(calls)), {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
					if tc.get("id"):
						call["id"] = tc["id"]
					fn = tc.get("function") or {}
					call["function"]["name"] += fn.get("name") or ""
					args = fn.get("arguments")
					call["function"]["arguments"] += args if isinstance(args, str) else (json.dumps(args) if args else "")
					# Keep provider extras (Gemini sends a thought signature it needs back on the next call).
					for k, v in tc.items():
						if k not in ("index", "id", "type", "function"):
							call[k] = v
	except requests.RequestException:
		raise LLMError("The AI service took too long to respond. Please try again.")
	finally:
		res.close()
	message = {"role": "assistant", "content": "".join(content) or None}
	if calls:
		message["tool_calls"] = [calls[k] for k in sorted(calls)]
	usage = dict(usage or {})
	usage["_finish"] = finish[0]
	return message, usage


def _cut_off_empty(message, finish):
	"""A thinking model used the whole token budget on thinking and wrote nothing."""
	return finish == "length" and not (message.get("content") or "").strip() and not message.get("tool_calls")


def _more_room(settings, max_tokens):
	return cint(max_tokens or settings.max_tokens or 700) < 4096


def _payload(settings, model, messages, tools, tool_choice, max_tokens):
	payload = {
		"model": model,
		"messages": messages,
		"max_tokens": cint(max_tokens or settings.max_tokens or 700),
	}
	# Gemini 3 models loop and slow down when temperature is below 1.0 (Google's guidance), so leave it at their default.
	if not (_is_gemini(settings) and "gemini-3" in model.lower()):
		payload["temperature"] = flt(settings.temperature) if settings.temperature is not None else 0.1
	effort = _reasoning_effort(settings)
	if effort and not frappe.cache().get_value(_unsupported_cache_key(settings, model)):
		payload["reasoning_effort"] = effort
		# Thinking tokens count against max_tokens on some providers; leave room so the answer is not cut off.
		if effort != "none":
			payload["max_tokens"] = max(payload["max_tokens"], 2048)
	if tools:
		payload["tools"] = tools
		payload["tool_choice"] = tool_choice
	return payload


def _post(settings, headers, payload, limit, model, n_messages):
	try:
		stream = bool(payload.get("stream"))
		res = _http().post(get_endpoint(settings), headers=headers, json=payload, timeout=(10, limit), stream=stream)
		if res.status_code == 400 and stream and "stream_options" in res.text:
			# Some providers stream but do not accept stream_options; usage is then not reported.
			payload.pop("stream_options")
			res = _http().post(get_endpoint(settings), headers=headers, json=payload, timeout=(10, limit), stream=stream)
		if res.status_code == 400 and "reasoning_effort" in payload and any(w in res.text.lower() for w in ("reasoning", "thinking")):
			# This model does not accept the thinking parameter: remember that and retry without it.
			frappe.cache().set_value(_unsupported_cache_key(settings, model), 1, expires_in_sec=86400)
			payload.pop("reasoning_effort")
			res = _http().post(get_endpoint(settings), headers=headers, json=payload, timeout=(10, limit), stream=stream)
		return res
	except requests.Timeout:
		frappe.logger("bee_ai").warning(f"AI call timed out after {limit:.0f}s (model {model}, {n_messages} messages)")
		raise LLMError("The AI service took too long to respond. Please try again.", True, 60)
	except LLMError:
		raise
	except Exception as e:
		frappe.log_error(title="Bee AI", message=f"Bee AI connection failed: {e}")
		raise LLMError("Could not reach the AI service. Please try again in a moment.", True, SHORT_COOLDOWN)
