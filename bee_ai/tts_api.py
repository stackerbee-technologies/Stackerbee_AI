"""Text-to-speech for reading answers aloud. Uses an OpenAI-compatible /audio/speech endpoint when a TTS key is set,
otherwise tells the browser to use its own free voice."""

import base64

import frappe
import requests
from frappe.utils import cint

from bee_ai.engine import access as acc


@frappe.whitelist()
def synthesize(text, voice=None):
	settings = acc.get_settings()
	access = acc.get_user_access(settings=settings)
	if not access["allowed"] or not access["can_voice"] or not cint(settings.enable_voice_output):
		return {"use_browser_api": True}
	text = (text or "").strip()
	if not text:
		return {"use_browser_api": True}

	api_key = None
	try:
		api_key = settings.get_password("tts_openai_api_key", raise_exception=False)
	except Exception:
		api_key = None
	api_key = api_key or frappe.conf.get("bee_ai_tts_api_key")
	if not api_key:
		return {"use_browser_api": True}

	payload = {
		"model": settings.tts_model or "gpt-4o-mini-tts",
		"voice": voice or settings.default_tts_voice or "alloy",
		"input": text[:4000],
		"response_format": "mp3",
	}
	if settings.tts_voice_instructions:
		payload["instructions"] = settings.tts_voice_instructions
	base_url = (settings.tts_base_url or "https://api.openai.com/v1").rstrip("/")
	try:
		res = requests.post(
			f"{base_url}/audio/speech",
			headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
			json=payload,
			timeout=30,
		)
	except Exception as e:
		frappe.log_error(title="Bee AI TTS", message=f"Bee AI TTS failed: {e}")
		return {"use_browser_api": True}
	if res.status_code != 200:
		frappe.log_error(title="Bee AI TTS", message=f"Bee AI TTS error {res.status_code}: {res.text[:500]}")
		return {"use_browser_api": True}
	acc.record_usage(count_query=False)
	return {"audio": "data:audio/mpeg;base64," + base64.b64encode(res.content).decode()}
