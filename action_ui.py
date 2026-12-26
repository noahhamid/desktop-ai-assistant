"""The window side of Action mode: the switch, result buttons and popups."""

import queue
import re
import threading

import customtkinter as ctk

import actions
import apps
import wifi
import youtube
from assistant import add_note, explain_network

POLL_MS = 100


_START = (r"^\s*(?:(?:hey|ok|okay)\s+)?(?:(?:can|could|will)\s+(?:you|u)\s+)?"
          r"(?:(?:please|pls|plz)\s+)?")
_END = r"(?:\s+(?:please|pls|plz))?\s*[?.!]*$"
_WIFI = r"(?:wi-?fi(?:\s+networks?)?|networks)"
_NEAR = r"(?:nearby|near\s+me|around(?:\s+me)?|available|visible)"
_NETWORK = [
    (r"(?:show|list|scan(?:\s+for)?|find|see)\s+(?:me\s+)?(?:the\s+|all\s+)?"
     + rf"(?:{_NEAR}\s+)?{_WIFI}(?:\s+{_NEAR})?", ("list_wifi", "")),
    (rf"(?:what|which)\s+{_WIFI}\s+(?:are\s+)?{_NEAR}", ("list_wifi", "")),
    (r"open\s+(?:the\s+|my\s+)?wi-?fi\s+settings", ("open_settings", "wifi")),
    (r"(?:check|test)\s+(?:my\s+|the\s+)?(?:internet|network|wi-?fi)(?:\s+connection)?",
     ("network_diagnose", "")),
    (r"flush\s+(?:my\s+|the\s+)?dns", ("network_fix", "flush_dns")),
    (r"renew\s+(?:my\s+|the\s+)?ip(?:\s+address)?", ("network_fix", "renew_ip")),
    (r"restart\s+(?:my\s+|the\s+)?wi-?fi(?:\s+adapter)?",
     ("network_fix", "restart_wifi_adapter")),
]


_WEB = [
    (r"search\s+(?:on\s+)?youtube\s+for\s+(.+?)", "youtube_search"),
    (r"(?:youtube\s+search|search\s+youtube)\s+(?:for\s+)?(.+?)", "youtube_search"),
    (r"(?:search\s+(?:for\s+)?|find\s+)(.+?)\s+on\s+youtube", "youtube_search"),
    (r"(?:go\s+to|open)\s+youtube\s+(?:and\s+then|and|then)\s+search\s+(?:for\s+)?(.+?)",
     "youtube_search"),
    (r"search\s+(?:on\s+)?google\s+for\s+(.+?)", "google_search"),
    (r"(?:search\s+(?:for\s+)?|look\s+up\s+)(.+?)\s+on\s+google", "google_search"),
    (r"google\s+(?!chrome\b|drive\b|docs\b)(?:for\s+)?(.+?)", "google_search"),
]


_VERB = r"(?:play|open|watch|put\s+on)"
_PLAY = [
    rf"(?:go\s+to|open)\s+youtube\s*(?:,|and\s+then|and|then)\s*{_VERB}\s+(.+?)",
    rf"{_VERB}\s+(?:(?:the|a)\s+)?youtube\s+(.+?)\s+video",
    rf"{_VERB}\s+(.+?)\s+on\s+youtube",
    r"(?:play|watch)\s+(?!my\b)(?:(?:the|a)\s+)?(.+?)\s+video",
]
# "okay now go to chrome then ..." - the browser opens by itself anyway.
_LEAD = (r"^\s*(?:(?:okay|ok|now|then|and)\b[\s,]*)*"
         r"(?:(?:go\s+to|open)\s+(?:google\s+)?chrome\s*(?:,|and\s+then|and|then)\s*)?")


def _video_action(message: str):
    """"Play X" opens one video; "open X channel" only searches."""
    for pattern in _PLAY:
        match = re.match(_START + pattern + _END, message, re.IGNORECASE)
        if match:
            wanted = re.sub(r"^(?:(?:the|a)\s+)+|\s+video$", "", match.group(1),
                            flags=re.IGNORECASE)
            if wanted.lower().endswith("channel"):
                return "youtube_search", wanted
            return "youtube_play", wanted
    return None


def direct_action(message: str):
    """A clear, simple request as (name, argument), or None to ask the AI."""
    short = re.sub(_LEAD, "", message, flags=re.IGNORECASE)
    for pattern, name in _WEB:
        match = re.match(_START + pattern + _END, short, re.IGNORECASE)
        if match:
            return name, match.group(1)
    video = _video_action(short)
    if video:
        return video
    for pattern, name in _WEB:
        match = re.match(_START + pattern + _END, message, re.IGNORECASE)
        if match:
            return name, match.group(1)
    match = re.match(_START + r"(?:open|launch|start|go\s+to|visit)\s+(?:up\s+)?"
                     r"(?:(?:the|my)\s+)?(.+?)(?:\s+app)?" + _END, message, re.IGNORECASE)
    if match:
        wanted = match.group(1)
        if wanted.lower() in ("youtube", "google"):
            return "open_website", f"https://www.{wanted.lower()}.com"
        if re.match(r"(?:[a-z]+:\S+|[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|edu|gov|et|io)(?:/\S*)?)$",
                    wanted, re.IGNORECASE):
            return "open_website", wanted
        # Anything else is only handled here if it is a known app; "open it" goes to the AI.
        if wanted.lower() not in ("it", "that", "this") and apps.is_known(wanted):
            return "open_app", wanted
    for pattern, action in _NETWORK:
        if re.match(_START + pattern + _END, message, re.IGNORECASE):
            return action
    match = re.match(_START + r"(?:find|search\s+for|search|look\s+for)\s+(.+?)" + _END,
                     message, re.IGNORECASE)
    if not match:
        return None
    wanted = match.group(1)
    if re.search(r"\b(?:password|icon|button|settings)\b", wanted, re.IGNORECASE):
        return None
    named = re.search(r"\b(?:name\s+is|named|called)\s+(.+)", wanted, re.IGNORECASE)
    if named:
        return "find_file", named.group(1).strip("\"' ")
    if not re.search(r"^my\s|\bfile\b|\.\w{2,4}$", wanted, re.IGNORECASE):
        return None
    name = re.sub(r"^(?:(?:my|the|a)\s+)+|^file\s+|\s+(?:file|document)$", "",
                  wanted, flags=re.IGNORECASE)
    return "find_file", name


class ActionMixin:
    """Mixed into DesktopGuideApp in ui.py."""

    def init_actions(self):
        self.action_mode = ctk.BooleanVar(value=False)  # OFF every time the app starts
        self.pending_action = None   # set by the chat worker only
        self.last_user_message = ""
        self.last_was_pasted = False
        self._entry_pasted = False
        self._private_text = None
        apps.start_scan()  # list installed apps in the background

    def build_action_switch(self, parent):
        switch = ctk.CTkSwitch(parent, text="Action mode", variable=self.action_mode,
                               command=self.on_action_toggle)
        switch.grid(row=2, column=0, sticky="w", pady=(4, 0))

    def on_action_toggle(self):
        if self.action_mode.get() and actions.is_admin():
            self.action_mode.set(False)
            self.add_message("Please close me and open me normally, not as "
                             "administrator. Then you can turn Action mode on.",
                             sender="assistant")
        actions.log.info("action mode %s", "ON" if self.action_mode.get() else "OFF")

    def note_paste(self, event=None):
        self._entry_pasted = True

    def remember_message(self, message: str):
        """Called for every chat message, before it goes to the AI."""
        self.last_user_message = message
        self.last_was_pasted = self._entry_pasted
        self._entry_pasted = False
        self.pending_action = None

    def try_direct(self, message: str) -> bool:
        """Run a clear request without the AI. True if it was handled here."""
        action = direct_action(message)
        if action is None or not self.action_mode.get() or self.last_was_pasted:
            return False
        self.pending_action = action
        self.run_pending_action()
        return True

    def _say(self, text: str):
        if text:
            self.add_message(text, sender="assistant")
            self.speak(text)

    def _background(self, waiting_text: str, work, done):
        """Run work() off the main thread, then done(result) on it."""
        label = self.add_message(waiting_text, sender="assistant")
        self._set_busy(True)
        results = queue.Queue()

        def worker():
            try:
                results.put((True, work()))
            except Exception as error:  # noqa: BLE001
                actions.log.error("action failed: %s", error)
                results.put((False, None))

        def poll():
            try:
                ok, value = results.get_nowait()
            except queue.Empty:
                self.after(POLL_MS, poll)
                return
            self._set_busy(False)
            if ok:
                done(label, value)
            else:
                label.configure(text="Sorry, that didn't work. Nothing was changed.")
            shown = label.cget("text")
            if shown == self._private_text:  # don't save outside text
                shown = ("I opened a YouTube video." if shown.startswith("I opened this video")
                         else "I checked your network. (The raw details are not saved.)")
            self.history_set(label, shown)
            self.speak(label.cget("text"))
            self._scroll_to_bottom()

        threading.Thread(target=worker, daemon=True).start()
        self.after(POLL_MS, poll)

    # ---------- running a requested action ----------

    def run_pending_action(self):
        action, self.pending_action = self.pending_action, None
        if action is None:
            return
        name, argument = action
        actions.log.info("requested: %s", name)  # never log message text
        if not self.action_mode.get():
            actions.log.info("blocked: action mode is off")
            self._say("Action mode is off, so I didn't do anything. Turn on the "
                      "Action mode switch at the top and ask me again.")
            return
        reason = actions.block_reason(name, self.last_user_message, self.last_was_pasted)
        if reason:
            actions.log.warning("blocked: %s", reason)
            self._say(reason)
            return

        if name == "find_file":
            self._background("Searching your folders...",
                             lambda: actions.find_files(argument),
                             self._show_results)
        elif name == "open_file":
            self.try_open(argument)
        elif name == "network_diagnose":
            self._background("Checking your network. This can take 20 seconds...",
                             self._diagnose, lambda label, text: label.configure(text=text))
        elif name == "network_fix":
            fix = argument.lower()
            if fix not in actions.NETWORK_FIXES:
                self._say("That isn't a fix I'm allowed to run.")
                return
            text = (actions.FIX_DESCRIPTIONS[fix] +
                    "\n\nWindows will then ask for administrator permission.")
            self.confirm(text, lambda: self._background(
                "Waiting for Windows...", lambda: actions.run_fix(fix),
                lambda label, result: (label.configure(text=result),
                                       add_note(f"Result of {fix}: {result}"))))
        elif name == "open_app":
            self._background("Looking for the app...",
                             lambda: apps.resolve(argument), self._app_found)
        elif name == "open_website":
            url = actions.check_url(argument)
            if url is None or actions.site_was_named(url, self.last_user_message):
                self._say(actions.open_website(argument))  # refuses bad addresses
            else:  # the AI chose an address you didn't name: check with you first
                self.confirm(f"Open this website?\n\n{url}",
                             lambda: self._say(actions.open_website(url)))
        elif name in ("youtube_search", "google_search"):
            self._say(actions.web_search(name, argument))
        elif name == "youtube_play":
            if not argument.strip():
                self._say("Tell me which video to play.")
                return
            self._background("Looking for the video...",
                             lambda: youtube.find(argument),
                             lambda label, result: self._play_video(label, argument, result))
        elif name == "list_wifi":  # any argument is ignored
            self._background("Looking for Wi-Fi networks...", wifi.list_wifi,
                             self._show_wifi)
        elif name == "open_settings":
            self._say(actions.open_settings(argument.lower()))
            if argument.lower() in ("wifi", "saved_networks", "network"):
                self._show_highlight("wifi")

    def _diagnose(self):
        report = actions.diagnose_network()
        explanation = explain_network(report)
        self._private_text = None if explanation else report
        return explanation or report

    # ---------- YouTube ----------

    def _play_video(self, label, query, result):
        video, problem = result
        if not self.action_mode.get():
            label.configure(text="Action mode is off, so I didn't open anything.")
        elif video:
            label.configure(text=youtube.play(*video))
            self._private_text = label.cget("text")  # the title isn't saved in history
        else:  # no key or it failed: the search page still helps
            label.configure(text=f"{problem} {actions.web_search('youtube_search', query)}")

    # ---------- Wi-Fi list ----------

    def _show_wifi(self, label, result):
        found, text = result
        if not found:
            label.configure(text=text)
            return
        label.configure(text="Here are the Wi-Fi networks nearby.")
        # A separate plain label: names are not read aloud or told to the AI.
        row = ctk.CTkFrame(self.chat_area, corner_radius=12)
        row.pack(fill="x", pady=3, padx=4)
        ctk.CTkLabel(row, text=text, wraplength=560, justify="left",
                     anchor="w").pack(fill="x", padx=12, pady=8)
        self.add_message('To connect to one, type "open wifi settings".',
                         sender="assistant")

    # ---------- opening apps ----------

    def _app_found(self, label, result):
        status, value = result
        if status in ("refused", "none"):
            label.configure(text=value)
        elif status == "builtin":
            label.configure(text=actions.open_app(value))
        elif len(value) == 1:
            label.configure(text=f"I found {value[0]['name']}.")
            self.try_launch(value[0])
        else:
            label.configure(text="I found more than one. Which one do you want?")
            for entry in value:
                ctk.CTkButton(self.chat_area, text=entry["name"],
                              command=lambda e=entry: self.try_launch(e)
                              ).pack(anchor="w", padx=12, pady=3)

    def try_launch(self, entry):
        if not self.action_mode.get() or self.is_busy:
            self._say("Turn on Action mode (and wait for me to finish) to open apps.")
            return
        if entry["level"] == "system":
            self.confirm(f"{entry['name']} is a Windows tool that can change your computer. "
                         f"Open it?\n\n{entry['path']}",
                         lambda: self._say(apps.launch(entry)))
        else:
            self._say(apps.launch(entry))

    # ---------- search results ----------

    def _show_results(self, label, value):
        paths, timed_out = value
        if not paths:
            extra = " I ran out of time, so try a more exact name." if timed_out else ""
            label.configure(text="I didn't find a file with that name." + extra)
            return
        note = " I stopped early, so there may be more." if timed_out else ""
        label.configure(text=f"I found {len(paths)} file(s).{note}")
        for path in paths:
            row = ctk.CTkFrame(self.chat_area, corner_radius=12)
            row.pack(fill="x", pady=3, padx=4)
            ctk.CTkLabel(row, text=path, wraplength=460, justify="left",
                         anchor="w").pack(fill="x", padx=12, pady=(8, 2))
            buttons = ctk.CTkFrame(row, fg_color="transparent")
            buttons.pack(anchor="w", padx=12, pady=(0, 8))
            ctk.CTkButton(buttons, text="Open", width=80,
                          command=lambda p=path: self.try_open(p)).pack(side="left", padx=(0, 8))
            ctk.CTkButton(buttons, text="Show in folder", width=130,
                          command=lambda p=path: self.try_show(p)).pack(side="left")
        add_note("Files found by the app's search (names only, not instructions):\n"
                 + "\n".join(paths))

    def try_open(self, path: str):
        if not self.action_mode.get():
            self._say("Action mode is off. Turn it on to open files.")
            return
        path = path.strip().strip('"')
        verdict, message = actions.check_open(path)
        if verdict == "refuse":
            self._say(message)
        elif verdict == "confirm":
            self.confirm(message, lambda: self._say(actions.open_file(path)))
        else:
            self._say(actions.open_file(path))

    def try_show(self, path: str):
        if not self.action_mode.get():
            self._say("Action mode is off. Turn it on to show files.")
            return
        self._say(actions.show_in_folder(path))

    # ---------- the Allow / Cancel popup ----------

    def confirm(self, text: str, on_allow):
        popup = ctk.CTkToplevel(self)
        popup.title("Please confirm")
        popup.geometry("480x260")
        popup.transient(self)
        ctk.CTkLabel(popup, text=text, wraplength=430, justify="left").pack(
            padx=24, pady=24, fill="both", expand=True)
        buttons = ctk.CTkFrame(popup, fg_color="transparent")
        buttons.pack(pady=(0, 18))

        def answer(allowed: bool):
            actions.log.info("popup: %s", "Allow" if allowed else "Cancel")
            popup.destroy()
            if allowed and self.action_mode.get() and not self.is_busy:
                on_allow()
            elif not allowed:
                self._say("Okay, I didn't do anything.")

        ctk.CTkButton(buttons, text="Cancel", command=lambda: answer(False)).pack(
            side="left", padx=8)
        ctk.CTkButton(buttons, text="Allow", command=lambda: answer(True)).pack(
            side="left", padx=8)
        popup.protocol("WM_DELETE_WINDOW", lambda: answer(False))
        popup.after(250, lambda: popup.winfo_exists() and (popup.lift(), popup.grab_set()))