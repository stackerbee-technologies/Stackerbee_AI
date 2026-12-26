frappe.pages["bee-ai"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Bee AI"), single_column: true });
	const $host = $(`<div class="bee-page-host"></div>`).appendTo(page.main);
	wrapper.bee_chat = new bee_ai.Chat({ wrapper: $host, mode: "page" });
	wrapper.bee_fit = () => bee_fit_page($host);
	$(window).on("resize.bee_ai_page", frappe.utils.debounce(wrapper.bee_fit, 100));
	wrapper.bee_fit();
	if (frappe.boot.bee_ai && frappe.boot.bee_ai.assistant_name) {
		frappe.utils.set_title(frappe.boot.bee_ai.assistant_name);
	}
};

frappe.pages["bee-ai"].on_page_show = function (wrapper) {
	if (wrapper.bee_fit) {
		wrapper.bee_fit();
		// custom themes can change the navbar size after load
		setTimeout(wrapper.bee_fit, 300);
	}
	const route = frappe.get_route();
	const session = route[1];
	if (wrapper.bee_chat && session && session !== wrapper.bee_chat.session) {
		wrapper.bee_chat.openSession(session);
	}
};

// Size the chat to the space left below whatever header the site's theme uses,
// so there is no gap or page scrollbar (navbar height differs between themes).
function bee_fit_page($host) {
	const el = $host && $host[0];
	if (!el || !el.offsetParent) return;
	const top = el.getBoundingClientRect().top + window.scrollY;
	const height = Math.max(320, window.innerHeight - top);
	el.style.height = height + "px";
	window.scrollTo(0, 0);
}
