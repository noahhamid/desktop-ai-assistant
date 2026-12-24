"""The small "Voice" window: choose the engine and the voice, and hear it."""

import queue
import threading

import customtkinter as ctk

import actions
import tts

SAMPLE = "Hello. This is how I will sound."
NAMES = {"windows": "Windows (on this PC)", "edge": "Edge (online)", "piper": "Piper (on this PC)"}


def open_voice_picker(app):
    old = getattr(app, "voice_picker", None)
    if old is not None and old.winfo_exists():
        old.lift()
        return
    window = ctk.CTkToplevel(app)
    app.voice_picker = window
    window.title("Voice")
    window.geometry("420x520")
    window.transient(app)
    engine, chosen = tts.settings()
    state = {"engine": engine, "voice": chosen, "request": 0}
    by_label = {label: key for key, label in NAMES.items()}

    menu = ctk.CTkOptionMenu(window, values=list(by_label),
                             command=lambda label: choose_engine(by_label[label]))
    menu.set(NAMES[engine])
    menu.pack(fill="x", padx=16, pady=(16, 6))
    note = ctk.CTkLabel(window, text="", wraplength=370, justify="left")
    note.pack(padx=16)
    voices = ctk.CTkScrollableFrame(window)
    voices.pack(fill="both", expand=True, padx=12, pady=12)

    def choose_engine(name):
        state.update(engine=name, voice="")
        tts.save_settings(name, "")
        app.speaker.stop()
        load()

    def choose_voice(name):
        state["voice"] = name
        tts.save_settings(state["engine"], name)
        app.speaker.stop()
        app.speaker.say(SAMPLE)
        note.configure(text=f"Chosen: {name}")

    def load():
        state["request"] += 1
        request, engine_now = state["request"], state["engine"]
        for widget in voices.winfo_children():
            widget.destroy()
        warning = " Edge sends the text it reads to Microsoft." if engine_now == "edge" else ""
        note.configure(text="Looking for voices..." + warning)
        results = queue.Queue()

        def worker():
            try:
                results.put(tts.list_voices(engine_now))
            except Exception as error:  # noqa: BLE001
                actions.log.warning("tts: can't list %s voices (%s)",
                                    engine_now, type(error).__name__)
                results.put(None)

        def poll():
            if not window.winfo_exists() or request != state["request"]:
                return
            try:
                found = results.get_nowait()
            except queue.Empty:
                window.after(100, poll)
                return
            if not found:
                note.configure(text="I couldn't list those voices. Check the internet for "
                                    "Edge, or the paths in .env for Piper." + warning)
                return
            note.configure(text="Click a voice to choose it and hear it." + warning)
            for name in found:
                ctk.CTkButton(voices, text=name,
                              command=lambda n=name: choose_voice(n)).pack(fill="x", pady=2)

        threading.Thread(target=worker, daemon=True).start()
        window.after(100, poll)

    load()
    window.after(250, lambda: window.winfo_exists() and window.lift())
    if hasattr(app, "_decorate_popup"):  # the Jarvis popup effect
        app._decorate_popup()