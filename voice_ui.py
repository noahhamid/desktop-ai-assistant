"""The window side of voice: the Speak button, the read-aloud switch and Stop."""

import queue
import re
import threading

import customtkinter as ctk

import actions
import tts
import tts_ui
import voice
from assistant import FriendlyError

POLL_MS = 100
RED = "#c62828"


class VoiceMixin:
    """Mixed into DesktopGuideApp in ui.py."""

    def init_voice(self):
        self.read_aloud = ctk.BooleanVar(value=False)  # OFF every time the app starts
        self.recorder = voice.Recorder()
        self.speaker = tts.Speaker()
        self.after(500, self._show_voice_notices)
        self.recording = False
        self.transcribing = False
        self._record_timer = None
        self._voice_session = 0  # New chat makes older recordings count for nothing
        self.protocol("WM_DELETE_WINDOW", self._close_app)

    def build_voice_controls(self, header, input_bar):
        bar = ctk.CTkFrame(header, fg_color="transparent")
        bar.grid(row=2, column=1, sticky="e", pady=(4, 0))
        ctk.CTkSwitch(bar, text="Read answers aloud", variable=self.read_aloud,
                      command=self.on_read_toggle).pack(side="left", padx=(0, 10))
        ctk.CTkButton(bar, text="Stop", width=70, height=28,
                      command=self.speaker.stop).pack(side="left")
        ctk.CTkButton(bar, text="Voice", width=70, height=28,
                      command=lambda: tts_ui.open_voice_picker(self)).pack(side="left", padx=(8, 0))
        self.mic_button = ctk.CTkButton(input_bar, text="Speak", width=100, height=40,
                                        corner_radius=12, font=self.message_font,
                                        command=self.on_mic)
        self.mic_button.grid(row=0, column=2, padx=(8, 0))
        self._mic_color = self.mic_button.cget("fg_color")

    def _show_voice_notices(self):
        try:
            self.add_message(self.speaker.notices.get_nowait(), sender="assistant")
        except queue.Empty:
            pass
        self.after(500, self._show_voice_notices)

    def on_read_toggle(self):
        if not self.read_aloud.get():
            self.speaker.stop()

    def speak(self, text: str):
        # Never talk while the microphone is open, or it would hear itself.
        if self.read_aloud.get() and not self.recording:
            self.speaker.say(text)

    def voice_set_busy(self, busy: bool):
        if not self.recording and not self.transcribing:
            self.mic_button.configure(state="disabled" if busy else "normal")

    def _mic_idle(self):
        self.mic_button.configure(text="Speak", fg_color=self._mic_color,
                                  state="disabled" if self.is_busy else "normal")

    def on_mic(self):
        if self.recording:
            self._finish_recording()
            return
        if self.is_busy or self.transcribing:
            return
        self.speaker.stop()
        try:
            self.recorder.start()
        except FriendlyError as error:
            self.add_message(error.friendly, sender="assistant")
            return
        self.recording = True
        self.mic_button.configure(text="Listening...", fg_color=RED)
        self._record_timer = self.after(voice.MAX_SECONDS * 1000, self._finish_recording)

    def _stop_microphone(self) -> bytes:
        if self._record_timer is not None:
            self.after_cancel(self._record_timer)
            self._record_timer = None
        self.recording = False
        return self.recorder.stop()

    def _finish_recording(self):
        if not self.recording:
            return
        sound = self._stop_microphone()
        problem = voice.check_sound(sound)
        if problem:
            actions.log.info("voice: recording not sent: %s", problem)
            self._mic_idle()
            self.add_message(problem, sender="assistant")
            return

        self.transcribing = True
        self.mic_button.configure(text="Writing...", state="disabled")
        session = self._voice_session
        results = queue.Queue()

        def worker(audio):
            try:
                results.put((voice.transcribe(audio), None))
            except FriendlyError as error:
                results.put((None, error.friendly))
            except Exception as error:  # noqa: BLE001
                actions.log.error("voice: %s", type(error).__name__)
                results.put((None, "Sorry, voice didn't work. Please type instead."))

        def poll():
            try:
                text, problem = results.get_nowait()
            except queue.Empty:
                self.after(POLL_MS, poll)
                return
            self.transcribing = False
            self._mic_idle()
            if session != self._voice_session:
                return
            if problem:
                self.add_message(problem, sender="assistant")
            else:
                self._use_transcript(text)

        threading.Thread(target=worker, args=(sound,), daemon=True).start()
        del sound  # the worker has the only copy, and drops it when done
        self.after(POLL_MS, poll)

    def _use_transcript(self, text: str):
        """Spoken words go in the box, then travel exactly like typed ones."""
        # Speech adds commas that typing usually doesn't: "Hey, open it, please."
        text = re.sub(r"^(hey|ok|okay),\s*", r"\1 ", text, flags=re.IGNORECASE)
        text = re.sub(r",\s*(?=(?:please|pls)\W*$)", " ", text, flags=re.IGNORECASE)
        box_was_empty = not self.entry.get().strip()
        if box_was_empty:
            self._entry_pasted = False
            self.entry.delete(0, "end")
        else:  # keep what is there (and whether it was pasted)
            self.entry.insert("end", " ")
        self.entry.insert("end", text)
        self.entry.focus()
        if box_was_empty and not voice.confirm_first() and not self.is_busy:
            self.on_send()  # the same road, and the same checks, as typing

    def reset_voice(self):
        """Used by New chat and closing: stop talking and listening."""
        self._voice_session += 1
        if self.recording:
            self._stop_microphone()  # the sound is thrown away
            self._mic_idle()
        self.speaker.stop()

    def _close_app(self):
        self.reset_voice()
        self.destroy()