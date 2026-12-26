/* Navbar microphone: "open sales invoice" navigates; anything else is asked to Bee AI.
   Shown only when Voice Input is enabled in Bee AI Settings and the user's role allows voice. */

frappe.provide("frappe.ui");

if (!window.bee_voice_control_initialized) {
	window.bee_voice_control_initialized = true;

	frappe.ui.VoiceControl = class {
		constructor() {
			this.is_listening = false;
			this.recognition = null;
			this.setup_navbar_button();
		}

		setup_navbar_button() {
			if ($("#voice-control-wrapper").length) return;
			const mic_html = `
				<li class="nav-item" id="voice-control-wrapper" style="list-style:none;display:flex;align-items:center;padding:0 6px">
					<a class="nav-link" id="voice-search-btn" title="${__("Voice command")}" style="cursor:pointer;display:flex;align-items:center">
						<svg id="mic-icon" width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5.3-3a5.3 5.3 0 0 1-10.6 0H5a7 7 0 0 0 6 6.9V21h2v-3.1a7 7 0 0 0 6-6.9z"/></svg>
					</a>
				</li>`;
			const notification_item = $(".notifications-icon").closest(".nav-item");
			if (notification_item.length) {
				$(notification_item[0]).before(mic_html);
			} else {
				$(".navbar-right, .navbar-nav.ml-auto").first().prepend(mic_html);
			}
			$(document)
				.off("click", "#voice-search-btn")
				.on("click", "#voice-search-btn", (e) => {
					e.preventDefault();
					this.is_listening ? this.stop() : this.start();
				});
		}

		start() {
			const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
			if (!SR) {
				frappe.msgprint(__("Voice input needs Google Chrome or Microsoft Edge."));
				return;
			}
			this.recognition = new SR();
			this.recognition.lang = (frappe.boot.bee_ai && frappe.boot.bee_ai.voice_language) || "en-IN";
			this.recognition.continuous = false;
			this.recognition.interimResults = false;
			this.recognition.onstart = () => {
				this.is_listening = true;
				$("#mic-icon").css("color", "#e03636");
				frappe.show_alert({ message: __("Listening…"), indicator: "blue" }, 3);
			};
			this.recognition.onresult = (event) => {
				const text = event.results[event.results.length - 1][0].transcript.trim();
				this.stop();
				this.process(text);
			};
			this.recognition.onerror = () => this.stop();
			this.recognition.onend = () => this.stop();
			this.recognition.start();
		}

		stop() {
			if (!this.is_listening) return;
			this.is_listening = false;
			if (this.recognition) this.recognition.stop();
			$("#mic-icon").css("color", "");
		}

		process(text) {
			const lower = text.toLowerCase();
			const nav = lower.match(/^(?:open|go to|show list of|list)\s+(.+)$/);
			if (nav) {
				const target = nav[1].trim();
				const shortcuts = { home: "home", dashboard: "home", profile: "user-profile", todo: "List/ToDo" };
				if (shortcuts[target]) return frappe.set_route(shortcuts[target]);
				const can_read = (frappe.boot.user && frappe.boot.user.can_read) || [];
				const match = can_read.find((d) => d.toLowerCase() === target || d.toLowerCase() === target.replace(/s$/, ""));
				if (match) {
					frappe.show_alert({ message: __("Opening {0}", [__(match)]), indicator: "green" });
					return frappe.set_route("List", match);
				}
			}
			// Not a navigation command: ask the assistant.
			if (bee_ai.launcher) {
				bee_ai.launcher.chat && (bee_ai.launcher.chat.voiceQuestion = true);
				bee_ai.launcher.ask(text);
			} else {
				frappe.set_route("bee-ai");
			}
		}
	};

	$(document).on("app_ready", () => {
		const b = frappe.boot.bee_ai;
		if (!b || !b.allowed || !b.voice_input) return;
		setTimeout(() => new frappe.ui.VoiceControl(), 800);
	});
}
