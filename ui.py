"""The window and chat interface for Desktop Guide."""

import queue
import sys
import threading

import customtkinter as ctk

import actions
import history
import overlay
import screen_locator
from action_ui import ActionMixin
from voice_ui import VoiceMixin
from history_ui import HistoryMixin
from assistant import check_safety, explain_pc_check, get_reply, reset_history
from pc_check import PCCheckError, plain_summary, read_pc_info, report_for_ai

WELCOME_MESSAGE = (
    "Hi! I'm your computer guide. Click one of the buttons above, "
    "or type any question below. Press Check my PC at the top and I'll take "
    "a quick look at how your computer is doing. Not sure about a link, "
    "email or message? Press Is this safe? and I'll help you check it."
)
THINKING_TEXT = "Thinking..."
PC_CHECK_TITLE = "PC check results"
CHECKING_TEXT = "Checking your PC. This takes a few seconds..."
SAFETY_TITLE = "Safety check"
SAFETY_CHECKING_TEXT = "Looking carefully at this. It takes a few seconds..."
POLL_MS = 100  # how often the window checks whether the reply has arrived

# Texts for the "Is this safe?" popup window.
SAFETY_POPUP_TITLE = "Is this safe?"
SAFETY_POPUP_PROMPT = "Paste the link, email, or message you're unsure about"
SAFETY_POPUP_TIP = (
    "I only read the words. I never open links or visit websites. "
    "Please don't paste passwords or bank details."
)
SAFETY_EMPTY_HINT = "Please paste something to check first."
SAFETY_BUSY_HINT = "I'm still busy with another answer. Please wait a moment."
SAFETY_PREVIEW_CHARS = 200  # how much of the pasted text is echoed in the chat

# The quick-help buttons: (text on the button, question that gets sent).
QUICK_HELP = [
    ("Wi-Fi", "How do I connect to Wi-Fi?"),
    ("Screenshot", "How do I take a screenshot?"),
    ("Print", "How do I print a document?"),
    ("Install an app", "How do I install an app?"),
    ("Slow computer", "My computer is slow. What can I do?"),
]
QUICK_FONT_SIZE = 12  # if a button's text is ever cut off, make this smaller

# Colors are (light mode, dark mode) pairs.
USER_BUBBLE = ("#2b7de9", "#1f6aa5")
USER_TEXT = ("#ffffff", "#ffffff")
ASSISTANT_BUBBLE = ("#e3e3e3", "#3a3a3a")
ASSISTANT_TEXT = ("#1a1a1a", "#f0f0f0")
SUBTITLE_TEXT = ("#5f6368", "#a8a8a8")
QUICK_BUTTON = ("#dbe9fb", "#2a3b52")
QUICK_BUTTON_HOVER = ("#c5dcf8", "#34495f")
QUICK_BUTTON_TEXT = ("#14508f", "#cfe3fa")
SAFE_BUTTON = ("#2f855a", "#2f7d57")
SAFE_BUTTON_HOVER = ("#276749", "#276a4a")
SAFE_BUTTON_TEXT = ("#ffffff", "#ffffff")
HINT_TEXT = ("#b3261e", "#f2b8b5")
OUTLINE_BORDER = ("#b5b5b5", "#5a5a5a")
OUTLINE_TEXT = ("#1a1a1a", "#f0f0f0")
OUTLINE_HOVER = ("#dcdcdc", "#3a3a3a")

BUBBLE_WRAP = 460  # how wide (in pixels) a message can get before it wraps

# A backup for "Show me": if the AI doesn't add a [SHOW: ...] tag, but the
# person's own message has one of these "point at something" words together
# with a target word, highlight that target anyway.
_SHOW_ASK_WORDS = ("where", "show me", "point", "find", "highlight")
_SHOW_KEYWORD_TARGETS = {
    "start": "start",
    "search": "search",
    "wifi": "wifi",
    "wi-fi": "wifi",
    "network": "wifi",
    "volume": "volume",
    "sound": "volume",
    "battery": "battery",
    "clock": "clock",
    "time": "clock",
    "notifications": "notifications",
}


def _keyword_fallback_target(message: str):
    """A simple backup for when the AI doesn't add a [SHOW: ...] tag.

    If the message has one of a few "point at something" words together
    with a target word, return that target name; otherwise None.
    """
    lowered = message.lower()
    if not any(word in lowered for word in _SHOW_ASK_WORDS):
        return None
    for word, target in _SHOW_KEYWORD_TARGETS.items():
        if word in lowered:
            return target
    return None


class DesktopGuideApp(HistoryMixin, VoiceMixin, ActionMixin, ctk.CTk):
    def __init__(self):
        super().__init__()

        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme("blue")

        self.title("Desktop Guide")
        self.geometry("760x720")
        self.minsize(720, 560)  # wide enough for all 5 quick-help buttons in one row

        self.is_busy = False            # True while waiting for the AI
        self.thinking_label = None      # the "Thinking..." bubble's text label
        self._safety_reply = False      # True while a safety verdict is on its way
        self.reply_queue = queue.Queue()  # the background thread drops replies here
        self.quick_buttons = []         # the quick-help buttons (disabled while busy)
        self.safety_popup = None        # the "Is this safe?" window, when it is open
        self.safety_textbox = None      # the box inside that window
        self.safety_hint = None         # the small message under the box
        self.locate_queue = queue.Queue()  # the background thread drops highlight positions here
        self.current_overlay = None     # the on-screen highlight, if one is showing
        self.last_show_target = None    # the target to re-show with the Show me button
        self._show_lookup_busy = False  # True while a highlight position is being looked up

        self.init_actions()
        self.init_voice()
        self.init_history()
        self._build_widgets()
        self.add_message(WELCOME_MESSAGE, sender="assistant")

    # ---------- building the window ----------

    def _build_widgets(self):
        # Layout: title on top, then quick-help buttons, then the chat area
        # (which grows), then the input bar at the bottom.
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        title_font = ctk.CTkFont(size=24, weight="bold")
        small_font = ctk.CTkFont(size=13)
        quick_font = ctk.CTkFont(size=QUICK_FONT_SIZE)
        self.message_font = ctk.CTkFont(size=15)
        self.message_title_font = ctk.CTkFont(size=15, weight="bold")

        # -- title row: name on the left, buttons on the right --
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        header.grid_columnconfigure(0, weight=1)

        self.title_label = ctk.CTkLabel(
            header, text="Desktop Guide", font=title_font, anchor="w"
        )
        self.title_label.grid(row=0, column=0, sticky="w")

        subtitle = ctk.CTkLabel(
            header,
            text="Friendly help with everyday computer questions",
            font=small_font,
            text_color=SUBTITLE_TEXT,
            anchor="w",
        )
        subtitle.grid(row=1, column=0, sticky="w")
        self.build_action_switch(header)

        header_buttons = ctk.CTkFrame(header, fg_color="transparent")
        header_buttons.grid(row=0, column=1, rowspan=2, sticky="e")

        self.safe_button = ctk.CTkButton(
            header_buttons,
            text="Is this safe?",
            width=112,
            height=36,
            corner_radius=12,
            font=small_font,
            fg_color=SAFE_BUTTON,
            hover_color=SAFE_BUTTON_HOVER,
            text_color=SAFE_BUTTON_TEXT,
            command=self.on_check_safety,
        )
        self.safe_button.pack(side="left", padx=(0, 8))

        self.check_button = ctk.CTkButton(
            header_buttons,
            text="Check my PC",
            width=112,
            height=36,
            corner_radius=12,
            font=small_font,
            command=self.on_check_pc,
        )
        self.check_button.pack(side="left", padx=(0, 8))

        self.show_button = ctk.CTkButton(
            header_buttons,
            text="Show me",
            width=100,
            height=36,
            corner_radius=12,
            font=small_font,
            state="disabled",  # turns on once the assistant points at something
            command=self.on_show_me,
        )
        self.show_button.pack(side="left", padx=(0, 8))

        self.new_chat_button = ctk.CTkButton(
            header_buttons,
            text="New chat",
            width=92,
            height=36,
            corner_radius=12,
            font=small_font,
            fg_color="transparent",
            border_width=2,
            border_color=OUTLINE_BORDER,
            text_color=OUTLINE_TEXT,
            hover_color=OUTLINE_HOVER,
            command=self.on_new_chat,
        )
        self.new_chat_button.pack(side="left")

        self.history_button = ctk.CTkButton(
            header_buttons, text="History", width=92, height=36, corner_radius=12,
            font=small_font, command=self.on_history,
        )
        self.history_button.pack(side="left", padx=(8, 0))

        # -- quick-help buttons: one row of 5 equal-width buttons --
        quick_bar = ctk.CTkFrame(self, fg_color="transparent")
        quick_bar.grid(row=1, column=0, sticky="ew", padx=13, pady=(4, 8))

        for column, (label, question) in enumerate(QUICK_HELP):
            quick_bar.grid_columnconfigure(column, weight=1, uniform="quick")
            button = ctk.CTkButton(
                quick_bar,
                text=label,
                height=36,
                corner_radius=12,
                font=quick_font,
                fg_color=QUICK_BUTTON,
                hover_color=QUICK_BUTTON_HOVER,
                text_color=QUICK_BUTTON_TEXT,
                command=lambda q=question: self.send_message(q),
            )
            button.grid(row=0, column=column, sticky="ew", padx=3)
            self.quick_buttons.append(button)

        # -- chat area --
        self.chat_area = ctk.CTkScrollableFrame(self, corner_radius=14)
        self.chat_area.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 6))

        # -- input bar --
        input_bar = ctk.CTkFrame(self, fg_color="transparent")
        input_bar.grid(row=3, column=0, sticky="ew", padx=14, pady=(6, 14))
        input_bar.grid_columnconfigure(0, weight=1)

        self.entry = ctk.CTkEntry(
            input_bar,
            placeholder_text="Type your question here...",
            height=40,
            corner_radius=12,
            font=self.message_font,
        )
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<Return>", self.on_send)
        self.entry.bind("<<Paste>>", self.note_paste)

        self.send_button = ctk.CTkButton(
            input_bar,
            text="Send",
            width=80,
            height=40,
            corner_radius=12,
            font=self.message_font,
            command=self.on_send,
        )
        self.send_button.grid(row=0, column=1)
        self.build_voice_controls(header, input_bar)

        self.entry.focus()

    # ---------- chat messages ----------

    def add_message(self, text: str, sender: str, title: str = None):
        """Show one message bubble and return its text label.

        sender is 'user' or 'assistant'. If a title is given, it is shown in
        bold at the top of the bubble.
        """
        is_user = sender == "user"
        text_color = USER_TEXT if is_user else ASSISTANT_TEXT

        row = ctk.CTkFrame(self.chat_area, fg_color="transparent")
        row.pack(fill="x", pady=5)

        bubble = ctk.CTkFrame(
            row,
            corner_radius=16,
            fg_color=USER_BUBBLE if is_user else ASSISTANT_BUBBLE,
        )
        bubble.pack(side="right" if is_user else "left", padx=4)

        if title:
            title_label = ctk.CTkLabel(
                bubble,
                text=title,
                justify="left",
                text_color=text_color,
                font=self.message_title_font,
            )
            title_label.pack(padx=14, pady=(10, 0), anchor="w")

        label = ctk.CTkLabel(
            bubble,
            text=text,
            wraplength=BUBBLE_WRAP,
            justify="left",
            text_color=text_color,
            font=self.message_font,
        )
        label.pack(padx=14, pady=(4, 10) if title else 10)
        self.track_message(label, sender, None if text == WELCOME_MESSAGE else text, title)

        self._scroll_to_bottom()
        return label

    def _scroll_to_bottom(self):
        # Wait a moment so the new message has been drawn, then scroll down.
        self.after(50, lambda: self.chat_area._parent_canvas.yview_moveto(1.0))

    # ---------- sending and receiving ----------

    def on_send(self, event=None):
        """Called by the Send button and the Enter key: sends what was typed."""
        if self.is_busy:  # ignore Enter while we're waiting for a reply
            return

        message = self.entry.get().strip()
        if not message:
            return

        self.entry.delete(0, "end")
        self.send_message(message)

    def send_message(self, message: str):
        """Send one message, whether it was typed or came from a quick button."""
        if self.is_busy:
            return

        self.speaker.stop()
        self.remember_message(message)
        self.add_message(message, sender="user")
        if self.try_direct(message):
            return
        self.thinking_label = self.add_message(THINKING_TEXT, sender="assistant")
        self._set_busy(True)

        # Ask the AI in a background thread so the window stays responsive.
        threading.Thread(target=self._worker, args=(message,), daemon=True).start()
        self.after(POLL_MS, self._check_for_reply)

    def _worker(self, message: str):
        """Runs in the background thread. Never touches the window directly."""
        try:
            reply, show_target, self.pending_action = get_reply(message)
        except Exception:  # get_reply shouldn't raise, but just in case
            reply, show_target = "Sorry, something went wrong. Please try again.", None

        if show_target:
            print(f"[ui] AI tag requested target '{show_target}'", file=sys.stderr)
        else:
            print("[ui] no [SHOW: ...] tag in the reply", file=sys.stderr)
            fallback_target = _keyword_fallback_target(message)
            if fallback_target:
                print(f"[ui] keyword fallback matched target '{fallback_target}'",
                      file=sys.stderr)
                show_target = fallback_target
            else:
                print("[ui] keyword fallback found no match either", file=sys.stderr)

        self.reply_queue.put((reply, show_target))

    def _check_for_reply(self):
        """Runs on the main thread. Looks for a finished reply every 0.1 s."""
        try:
            reply, show_target = self.reply_queue.get_nowait()
        except queue.Empty:
            self.after(POLL_MS, self._check_for_reply)
            return

        # Swap the "Thinking..." text for the real reply.
        self.thinking_label.configure(text=reply)
        saved = history.safety_summary(reply) if self._safety_reply else reply
        self._safety_reply = False
        self.history_set(self.thinking_label, saved)
        self.thinking_label = None
        self._set_busy(False)
        self._scroll_to_bottom()
        self.speak(reply)

        if show_target:
            self._show_highlight(show_target)
        self.run_pending_action()

    def _set_busy(self, busy: bool):
        """Turn every button off while waiting, and back on afterwards."""
        self.is_busy = busy
        self.voice_set_busy(busy)
        state = "disabled" if busy else "normal"
        self.send_button.configure(state=state)
        self.safe_button.configure(state=state)
        self.check_button.configure(state=state)
        self.new_chat_button.configure(state=state)
        self.history_button.configure(state=state)
        for button in self.quick_buttons:
            button.configure(state=state)
        if not busy:
            self.entry.focus()
            # The Show me button stays disabled until there is a target to
            # show, and disabled again while a lookup is already running.
            if self.last_show_target and not self._show_lookup_busy:
                self.show_button.configure(state="normal")
        else:
            self.show_button.configure(state="disabled")

    # ---------- the "Show me" highlight ----------

    def on_show_me(self):
        """The Show me button: re-show the highlight from the last reply."""
        if self.last_show_target:
            self._show_highlight(self.last_show_target)
        else:
            self.add_message(
                "Ask me where something is first, like the Wi-Fi icon.",
                sender="assistant",
            )

    def _show_highlight(self, target: str):
        """Look up where `target` is and draw a highlight there.

        Read only, and runs in a background thread (an on-screen lookup can
        take a moment) so the window stays responsive. If no good position
        can be found, nothing is drawn and nothing is said: the chat reply
        already stands on its own.
        """
        if self._show_lookup_busy:
            return
        self._show_lookup_busy = True
        self.last_show_target = target
        self.show_button.configure(state="disabled")
        threading.Thread(target=self._locate_worker, args=(target,), daemon=True).start()
        self.after(POLL_MS, self._check_for_point)

    def _locate_worker(self, target: str):
        """Runs in the background thread. Never touches the window directly."""
        try:
            result = screen_locator.locate_debug(target)
        except Exception as error:  # noqa: BLE001 - this must never crash the app
            print(f"[ui] couldn't look up '{target}': {type(error).__name__}: {error}",
                  file=sys.stderr)
            result = {"point": None, "method": None, "error": str(error)}

        point = result["point"]
        if point is not None:
            print(f"[ui] '{target}' located via {result['method']} at "
                  f"({point['x']}, {point['y']})", file=sys.stderr)
        else:
            print(f"[ui] '{target}' not located: {result['error']}", file=sys.stderr)
        self.locate_queue.put(point)

    def _check_for_point(self):
        """Runs on the main thread. Looks for a finished lookup every 0.1 s."""
        try:
            point = self.locate_queue.get_nowait()
        except queue.Empty:
            self.after(POLL_MS, self._check_for_point)
            return

        self._show_lookup_busy = False
        if not self.is_busy:
            self.show_button.configure(state="normal")
        if point is not None:
            self._display_overlay(point["x"], point["y"])

    def _display_overlay(self, x: int, y: int):
        if self.current_overlay is not None:
            self.current_overlay.close()
        self.current_overlay = overlay.ShowMeOverlay(self, x, y)

    def _clear_highlight(self):
        """Used by New chat: remove any highlight and forget the target."""
        if self.current_overlay is not None:
            self.current_overlay.close()
            self.current_overlay = None
        self.last_show_target = None
        self.show_button.configure(state="disabled")

    # ---------- checking the PC ----------

    def on_check_pc(self):
        """Read the PC's numbers, then show the AI's explanation of them."""
        if self.is_busy:  # the button is disabled then, but be safe
            return

        # Only the answer is shown in the chat (under a title): the numbers
        # that go to the AI stay hidden.
        self.thinking_label = self.add_message(
            CHECKING_TEXT, sender="assistant", title=PC_CHECK_TITLE
        )
        self._set_busy(True)

        # Reading the PC and asking the AI both take a while, so they run in
        # a background thread. The reply comes back through the same queue.
        threading.Thread(target=self._pc_check_worker, daemon=True).start()
        self.after(POLL_MS, self._check_for_reply)

    def _pc_check_worker(self):
        """Runs in the background thread. Never touches the window directly."""
        try:
            info = read_pc_info()  # only reads: changes nothing on the PC
            reply = explain_pc_check(report_for_ai(info))
            if reply is None:  # no AI could answer: show the plain numbers
                reply = plain_summary(info)
        except PCCheckError as error:  # for example: psutil isn't installed
            reply = str(error)
        except Exception as error:  # noqa: BLE001
            print(f"[ui] PC check failed: {type(error).__name__}: {error}",
                  file=sys.stderr)
            reply = "Sorry, I couldn't check your PC just now. Please try again."
        self.reply_queue.put((reply, None))

    # ---------- checking if something is safe ----------

    def on_check_safety(self):
        """Open the small window where the user pastes something to check."""
        if self.is_busy:  # the button is disabled then, but be safe
            return

        if self.safety_popup is not None and self.safety_popup.winfo_exists():
            self.safety_popup.lift()  # already open: just bring it to the front
            return

        width, height = 560, 440
        popup = ctk.CTkToplevel(self)
        popup.title(SAFETY_POPUP_TITLE)
        popup.minsize(520, 380)
        popup.transient(self)  # keeps it in front of the main window

        # Open it in the middle of the main window.
        self.update_idletasks()
        x = self.winfo_x() + max((self.winfo_width() - width) // 2, 0)
        y = self.winfo_y() + max((self.winfo_height() - height) // 2, 0)
        popup.geometry(f"{width}x{height}+{x}+{y}")
        popup.protocol("WM_DELETE_WINDOW", self._close_safety_popup)

        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(2, weight=1)  # the text box takes the spare room

        heading = ctk.CTkLabel(
            popup,
            text=SAFETY_POPUP_TITLE,
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        )
        heading.grid(row=0, column=0, sticky="w", padx=20, pady=(18, 2))

        prompt = ctk.CTkLabel(
            popup,
            text=SAFETY_POPUP_PROMPT,
            font=self.message_font,
            anchor="w",
            justify="left",
            wraplength=480,
        )
        prompt.grid(row=1, column=0, sticky="w", padx=20, pady=(0, 8))

        textbox = ctk.CTkTextbox(
            popup,
            font=self.message_font,
            wrap="word",
            corner_radius=12,
            border_width=2,
        )
        textbox.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 8))

        tip = ctk.CTkLabel(
            popup,
            text=SAFETY_POPUP_TIP,
            font=ctk.CTkFont(size=12),
            text_color=SUBTITLE_TEXT,
            anchor="w",
            justify="left",
            wraplength=480,
        )
        tip.grid(row=3, column=0, sticky="w", padx=20)

        hint = ctk.CTkLabel(
            popup,
            text="",
            font=ctk.CTkFont(size=13),
            text_color=HINT_TEXT,
            anchor="w",
        )
        hint.grid(row=4, column=0, sticky="w", padx=20, pady=(4, 0))

        buttons = ctk.CTkFrame(popup, fg_color="transparent")
        buttons.grid(row=5, column=0, sticky="e", padx=20, pady=(6, 18))

        cancel_button = ctk.CTkButton(
            buttons,
            text="Cancel",
            width=90,
            height=38,
            corner_radius=12,
            font=self.message_font,
            fg_color="transparent",
            border_width=2,
            border_color=OUTLINE_BORDER,
            text_color=OUTLINE_TEXT,
            hover_color=OUTLINE_HOVER,
            command=self._close_safety_popup,
        )
        cancel_button.pack(side="left", padx=(0, 8))

        check_button = ctk.CTkButton(
            buttons,
            text="Check",
            width=110,
            height=38,
            corner_radius=12,
            font=self.message_font,
            fg_color=SAFE_BUTTON,
            hover_color=SAFE_BUTTON_HOVER,
            text_color=SAFE_BUTTON_TEXT,
            command=self.on_safety_submit,
        )
        check_button.pack(side="left")

        self.safety_popup = popup
        self.safety_textbox = textbox
        self.safety_hint = hint

        # Windows can open a new window behind the old one, so a moment later
        # we bring it to the front and make it the only window that reacts.
        popup.after(250, self._focus_safety_popup)

    def _focus_safety_popup(self):
        popup = self.safety_popup
        if popup is None or not popup.winfo_exists():
            return
        try:
            popup.lift()
            popup.grab_set()  # the main window waits until this one is closed
        except Exception:  # noqa: BLE001 - not being modal is not a problem
            pass
        self.safety_textbox.focus()

    def _close_safety_popup(self):
        if self.safety_popup is not None and self.safety_popup.winfo_exists():
            self.safety_popup.destroy()
        self.safety_popup = None
        self.safety_textbox = None
        self.safety_hint = None
        self.entry.focus()

    def on_safety_submit(self):
        """The popup's Check button: close the popup and start the check."""
        if self.is_busy:
            self.safety_hint.configure(text=SAFETY_BUSY_HINT)
            return

        text = self.safety_textbox.get("1.0", "end").strip()
        if not text:
            self.safety_hint.configure(text=SAFETY_EMPTY_HINT)
            return

        self._close_safety_popup()
        self._start_safety_check(text)

    def _start_safety_check(self, text: str):
        # Echo a short preview of what was pasted, so the chat makes sense when
        # you scroll back. It is plain text: nothing in it can be clicked.
        preview = " ".join(text.split())
        if len(preview) > SAFETY_PREVIEW_CHARS:
            preview = preview[:SAFETY_PREVIEW_CHARS].rstrip() + "..."
        self.skip_history = True  # the pasted text is never saved
        label = self.add_message(f"Is this safe?\n{preview}", sender="user")
        self.skip_history = False
        self.history_set(label, "Is this safe? (The pasted text is not saved.)")
        self._safety_reply = True

        self.thinking_label = self.add_message(
            SAFETY_CHECKING_TEXT, sender="assistant", title=SAFETY_TITLE
        )
        self._set_busy(True)

        # Ask the AI in a background thread so the window stays responsive.
        threading.Thread(target=self._safety_worker, args=(text,), daemon=True).start()
        self.after(POLL_MS, self._check_for_reply)

    def _safety_worker(self, text: str):
        """Runs in the background thread. Never touches the window directly."""
        try:
            reply = check_safety(text)
        except Exception:  # check_safety shouldn't raise, but just in case
            reply = "Sorry, something went wrong. Please try again."
        self.reply_queue.put((reply, None))

    # ---------- starting over ----------

    def on_new_chat(self):
        """Clear the chat, make the assistant forget, and say hello again."""
        if self.is_busy:  # the button is disabled then, but be safe
            return

        for widget in self.chat_area.winfo_children():
            widget.destroy()

        reset_history()
        actions.forget_results()
        self.reset_voice()
        self._entry_pasted = False
        self._clear_highlight()
        self.history_new_chat()
        self.add_message(WELCOME_MESSAGE, sender="assistant")
        self.entry.focus()