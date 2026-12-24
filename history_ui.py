"""The window side of saved chats: recording messages and the History panel."""

import customtkinter as ctk

import actions
import history
from assistant import load_history

# Temporary "please wait" bubbles. They are saved only once they get an answer.
PLACEHOLDERS = {
    "Thinking...",
    "Checking your PC. This takes a few seconds...",
    "Looking carefully at this. It takes a few seconds...",
    "Searching your folders...",
    "Checking your network. This can take 20 seconds...",
    "Waiting for Windows...",
    "Looking for the app...",
    "Looking for Wi-Fi networks...",
}


class HistoryMixin:
    """Mixed into DesktopGuideApp in ui.py."""

    def init_history(self):
        self.save_history = ctk.BooleanVar(value=history.load_setting())
        self.skip_history = False   # True while adding a bubble that must not be saved
        self.history_panel = None
        self._history_list = None
        self.history_new_chat()

    def history_new_chat(self):
        self.chat_id = history.new_id()
        self.chat_created = history.now()
        self._records = []
        self._refresh_history()

    # ---------- recording ----------

    def track_message(self, label, sender: str, text, title=None):
        """Called for every new bubble. text=None means "nothing to save yet"."""
        if self.skip_history or text in PLACEHOLDERS:
            text = None
        record = {"label": label, "role": sender, "text": None, "title": title,
                  "time": history.now(),
                  "private": not self.save_history.get()}  # switched off: never written
        self._records.append(record)
        if text:
            self._store(record, text)

    def history_set(self, label, text: str):
        """A bubble got its real text (the answer replaced "Thinking...")."""
        for record in self._records:
            if label is not None and record["label"] is label:
                self._store(record, text)
                return

    def _store(self, record, text: str):
        if record["private"] or not self.save_history.get():
            return
        record["text"] = history.clean(text)
        messages = [
            {"role": r["role"], "text": r["text"], "time": r["time"],
             **({"title": r["title"]} if r["title"] else {})}
            for r in self._records if r["text"]
        ]
        if history.save(self.chat_id, messages, self.chat_created):
            self._refresh_history()

    def on_history_toggle(self):
        history.save_setting(self.save_history.get())
        if not self.save_history.get():  # messages not yet written stay unwritten
            for record in self._records:
                if not record["text"]:
                    record["private"] = True

    # ---------- the panel ----------

    def on_history(self):
        if self.history_panel is not None and self.history_panel.winfo_exists():
            self.history_panel.lift()
            return
        panel = ctk.CTkToplevel(self)
        panel.title("History")
        panel.geometry("460x560")
        panel.transient(self)
        ctk.CTkSwitch(panel, text="Save history", variable=self.save_history,
                      command=self.on_history_toggle).pack(anchor="w", padx=16, pady=(16, 8))
        self._history_list = ctk.CTkScrollableFrame(panel)
        self._history_list.pack(fill="both", expand=True, padx=12)
        ctk.CTkButton(panel, text="Delete all history",
                      command=self._ask_delete_all).pack(pady=12)
        self.history_panel = panel
        self._refresh_history()
        panel.after(250, lambda: panel.winfo_exists() and panel.lift())
        if hasattr(self, "_decorate_popup"):  # the Jarvis popup effect
            self._decorate_popup()

    def _refresh_history(self):
        panel = self.history_panel
        if panel is None or not panel.winfo_exists():
            return
        for widget in self._history_list.winfo_children():
            widget.destroy()
        chats = history.list_chats()
        if not chats:
            ctk.CTkLabel(self._history_list, text="No saved chats yet.").pack(pady=20)
        for chat in chats:
            active = chat["id"] == self.chat_id
            row = ctk.CTkFrame(self._history_list, fg_color="transparent")
            row.pack(fill="x", pady=3)
            marker = "●  " if active else ""
            ctk.CTkButton(
                row, anchor="w", border_width=3 if active else 1,
                text=f"{marker}{chat['title']}\n{chat['updated'][:16]}",
                command=lambda c=chat["id"]: self.open_chat(c),
            ).pack(side="left", fill="x", expand=True, padx=(0, 6))
            ctk.CTkButton(row, text="Delete", width=70,
                          command=lambda c=chat["id"]: self._ask_delete(c)
                          ).pack(side="right")

    def _history_blocked(self) -> bool:
        return self.is_busy or self.recording or self.transcribing

    def open_chat(self, chat_id: str):
        if self._history_blocked() or chat_id == self.chat_id:
            return
        chat = history.load(chat_id)
        if chat is None:
            self._refresh_history()
            return
        self.on_new_chat()  # clears the window, memory, search results and voice
        for widget in self.chat_area.winfo_children():
            widget.destroy()  # including the welcome message
        records = []
        self.skip_history = True
        try:
            for message in chat["messages"]:
                self._records = []
                label = self.add_message(message["text"], sender=message["role"],
                                         title=message.get("title"))
                records.append({"label": label, "role": message["role"],
                                "text": message["text"], "title": message.get("title"),
                                "time": message["time"], "private": False})
        finally:
            self.skip_history = False
        self.chat_id, self.chat_created, self._records = chat_id, chat["created"], records
        load_history(history.memory_turns(chat["messages"]))
        # Old messages can never start anything: only a new message can.
        self.last_user_message, self.pending_action = "", None
        self._refresh_history()

    # ---------- deleting ----------

    def _ask(self, question: str, on_yes):
        box = ctk.CTkToplevel(self)
        box.title("Please confirm")
        box.geometry("420x180")
        box.transient(self)
        ctk.CTkLabel(box, text=question, wraplength=370).pack(expand=True, padx=20, pady=16)
        buttons = ctk.CTkFrame(box, fg_color="transparent")
        buttons.pack(pady=(0, 16))

        def answer(yes: bool):
            box.destroy()
            if yes and not self._history_blocked():
                on_yes()

        ctk.CTkButton(buttons, text="Cancel", command=lambda: answer(False)).pack(
            side="left", padx=8)
        ctk.CTkButton(buttons, text="Delete", command=lambda: answer(True)).pack(
            side="left", padx=8)
        box.after(250, lambda: box.winfo_exists() and (box.lift(), box.grab_set()))
        if hasattr(self, "_decorate_popup"):
            self._decorate_popup()

    def _ask_delete(self, chat_id: str):
        def delete():
            history.delete(chat_id)
            actions.log.info("history: a chat was deleted")
            if chat_id == self.chat_id:
                self.on_new_chat()  # so the next message doesn't bring it back
            self._refresh_history()

        self._ask("Delete this chat? This can't be undone.", delete)

    def _ask_delete_all(self):
        def delete():
            history.delete_all()
            actions.log.info("history: all chats deleted")
            self.on_new_chat()
            self._refresh_history()

        self._ask("Delete ALL saved chats? This can't be undone.", delete)