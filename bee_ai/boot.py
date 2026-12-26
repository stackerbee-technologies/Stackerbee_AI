import frappe
from frappe.utils import cint


def boot_session(bootinfo):
	"""Small flags so the desk knows whether to show the chat button, without an extra request."""
	if frappe.session.user == "Guest":
		return
	try:
		from bee_ai.engine import access as acc

		settings = acc.get_settings()
		access = acc.get_user_access(settings=settings)
		bootinfo.bee_ai = {
			"allowed": access["allowed"],
			"assistant_name": settings.assistant_name or "Bee AI",
			"show_floating_button": bool(cint(settings.show_floating_button)),
			"voice_input": bool(cint(settings.enable_voice_input) and access["can_voice"]),
			"voice_language": settings.voice_language or "en-IN",
			"brand_color": settings.get("brand_color") or "",
			"logo": settings.get("assistant_logo") or "",
		}
	except Exception:
		bootinfo.bee_ai = {"allowed": False}
