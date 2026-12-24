"""Jarvis look for every screen of Desktop Guide. main.py imports JarvisApp."""

import math
import random
import time
import tkinter as tk

import ui

ctk = ui.ctk
BG, PANEL, CARD = "#02070d", "#071320", "#0b2033"
CYAN, DIM, TEXT = "#35d6ff", "#12445c", "#e8fbff"
COLORS = {"idle": "#1f9fcc", "listening": CYAN, "thinking": "#ffb23e", "speaking": "#7df9d0"}
LABELS = {"idle": "Click the core to talk", "listening": "Listening. Click to finish",
          "thinking": "Thinking", "speaking": "Speaking"}
BANDS, FRAME_MS = 36, 33
CHAT_COLUMN = 0  # 0 puts the chat on the left, 1 puts it on the right


def _apply_theme():
    """One theme for the main window, the popups, switches and result buttons."""
    ctk.set_default_color_theme("blue")
    styles = {
        "CTk": dict(fg_color=BG),
        "CTkToplevel": dict(fg_color=BG),
        "CTkFrame": dict(fg_color=CARD, top_fg_color=CARD, border_color=DIM),
        "CTkButton": dict(fg_color=CARD, hover_color="#14547a", border_color=CYAN,
                          border_width=1, text_color=TEXT, corner_radius=6),
        "CTkLabel": dict(text_color=TEXT),
        "CTkEntry": dict(fg_color=PANEL, border_color=CYAN, text_color=TEXT,
                         placeholder_text_color="#5b93aa"),
        "CTkTextbox": dict(fg_color=PANEL, border_color=CYAN, text_color=TEXT),
        "CTkSwitch": dict(fg_color=DIM, progress_color=CYAN, button_color=TEXT,
                          text_color=TEXT),
        "CTkScrollbar": dict(button_color=DIM, button_hover_color=CYAN),
    }
    for widget, values in styles.items():
        ctk.ThemeManager.theme[widget].update(values)
    ctk.set_default_color_theme = lambda *args: None  # stop ui.py resetting it


class MicMeter:
    """Reads how loud each frequency is. Nothing is saved or sent."""

    def __init__(self):
        self.stream = self.bands = None

    def start(self):
        try:
            import numpy as np
            import sounddevice as sd

            def callback(data, frames, when, status):
                spectrum = np.abs(np.fft.rfft(data[:, 0] * np.hanning(frames)))
                parts = np.array_split(spectrum[1:len(spectrum) // 4], BANDS)
                self.bands = [min(1.0, math.log1p(float(p.mean()) * 4) / 3) for p in parts]

            self.stream = sd.InputStream(channels=1, blocksize=2048, callback=callback)
            self.stream.start()
        except Exception as error:  # noqa: BLE001
            print(f"[jarvis] no live mic levels: {error}")
            self.stream = None

    def stop(self):
        if self.stream is not None:
            self.stream.close()
        self.stream = self.bands = None


class Orb(tk.Canvas):
    """The reactor: grid, radar sweep, particles, rings and frequency bars."""

    def __init__(self, parent):
        super().__init__(parent, bg=BG, highlightthickness=0, width=440, height=440,
                         cursor="hand2")
        self.levels = [0.0] * BANDS
        self.sweep = [self.create_arc(0, 0, 0, 0, extent=9, outline="", fill=c)
                      for c in ("#04101a", "#061a29", "#092a3f")]
        self.ripples = [self.create_oval(0, 0, 0, 0) for _ in range(3)]
        self.ticks = [self.create_line(0, 0, 0, 0, fill=DIM) for _ in range(90)]
        self.bars = [self.create_line(0, 0, 0, 0, width=3, capstyle="round")
                     for _ in range(BANDS * 2)]
        self.arcs = [self.create_arc(0, 0, 0, 0, style="arc", width=w, extent=e)
                     for w, e in ((4, 70), (4, 70), (1, 150), (7, 30), (2, 50))]
        self.dots = [(self.create_oval(0, 0, 0, 0, outline=""), random.random() * math.tau,
                      random.uniform(0.45, 1.0), random.uniform(0.1, 0.5))
                     for _ in range(36)]
        self.core = [self.create_oval(0, 0, 0, 0) for _ in range(3)]
        self.name = self.create_text(0, 0, text="JARVIS", fill=TEXT)
        self.status = self.create_text(0, 0, font=("Segoe UI", 12))
        self.hud = self.create_text(12, 10, anchor="nw", fill="#5b93aa",
                                    font=("Segoe UI", 10))
        self.bind("<Configure>", self._grid_lines)

    def _grid_lines(self, event):
        self.delete("grid")
        for x in range(0, event.width, 34):
            self.create_line(x, 0, x, event.height, fill="#06141f", tags="grid")
        for y in range(0, event.height, 34):
            self.create_line(0, y, event.width, y, fill="#06141f", tags="grid")
        self.tag_lower("grid")

    def _circle(self, item, cx, cy, r):
        self.coords(item, cx - r, cy - r, cx + r, cy + r)

    def draw(self, state, target):
        now, color = time.monotonic(), COLORS[state]
        self.levels = [o + (n - o) * (0.6 if n > o else 0.18)
                       for o, n in zip(self.levels, target)]
        loud = sum(self.levels) / BANDS
        w, h = self.winfo_width(), self.winfo_height()
        cx, cy = w / 2, h / 2 - 10
        size = max(60, min(w, h - 50) / 2 - 4)
        speed = {"idle": 25, "listening": 60, "thinking": 240, "speaking": 90}[state]

        for i, item in enumerate(self.sweep):
            self._circle(item, cx, cy, size * 0.92)
            self.itemconfig(item, start=(-now * speed + (18 - i * 9)) % 360)
        for i, item in enumerate(self.ripples):
            phase = (now * (0.9 if state == "speaking" else 0.3) + i / 3) % 1
            self._circle(item, cx, cy, size * (0.45 + phase * 0.55))
            self.itemconfig(item, outline=DIM if phase < 0.7 else "#0a2536")
        for i, item in enumerate(self.ticks):
            a = math.tau * i / 90 + now * 0.05
            r = size * (0.95 if i % 5 == 0 else 0.975)
            self.coords(item, cx + math.cos(a) * r, cy + math.sin(a) * r,
                        cx + math.cos(a) * size, cy + math.sin(a) * size)
        ring = self.levels + self.levels[::-1]
        inner = size * 0.62
        for i, (bar, level) in enumerate(zip(self.bars, ring)):
            a = math.tau * i / len(ring) - math.pi / 2
            outer = inner + 3 + level * size * 0.3
            c, s = math.cos(a), math.sin(a)
            self.coords(bar, cx + c * inner, cy + s * inner, cx + c * outer, cy + s * outer)
            self.itemconfig(bar, fill=TEXT if level > 0.75 else color)
        for i, (arc, r) in enumerate(zip(self.arcs, (0.54, 0.54, 0.48, 0.54, 0.86))):
            self._circle(arc, cx, cy, size * r)
            turn = -1 if i in (2, 4) else 1
            self.itemconfig(arc, outline=color,
                            start=(now * speed * turn + (0, 180, 40, 90, 260)[i]) % 360)
        for item, angle, r, rate in self.dots:
            a = angle + now * rate * speed / 60
            x, y = cx + math.cos(a) * size * r, cy + math.sin(a) * size * r
            self._circle(item, x, y, 1 + loud * 3)
            self.itemconfig(item, fill=color)
        pulse = 0.015 * math.sin(now * 2.5) + loud * 0.12
        for item, r, width in zip(self.core, (0.40, 0.33, 0.27), (1, 4, 1)):
            self._circle(item, cx, cy, size * (r + pulse))
            self.itemconfig(item, outline=color, width=width,
                            fill=PANEL if width == 4 else "")
        self.tag_raise(self.core[2])
        self.tag_raise(self.name)
        self.coords(self.name, cx, cy)
        self.itemconfig(self.name, font=("Segoe UI Light", -int(size * 0.12)))
        self.coords(self.status, cx, h - 16)
        self.itemconfig(self.status, text=LABELS[state], fill=color)


def _fake_levels(strength):
    t = time.monotonic()
    beat = 0.55 + 0.45 * math.sin(t * 7) * math.sin(t * 2.3)
    return [strength * beat * abs(math.sin(t * 5 + i * 0.7) * math.sin(t * 3.1 + i * 0.23))
            for i in range(BANDS)]


class JarvisApp(ui.DesktopGuideApp):
    def __init__(self):
        _apply_theme()
        for name in ("USER_BUBBLE", "ASSISTANT_BUBBLE", "SAFE_BUTTON", "OUTLINE_HOVER"):
            setattr(ui, name, (CARD, CARD))
        ui.USER_BUBBLE = ("#0f4f6e", "#0f4f6e")
        ui.ASSISTANT_TEXT = ui.OUTLINE_TEXT = ui.SAFE_BUTTON_TEXT = (TEXT, TEXT)
        ui.SAFE_BUTTON_HOVER = ("#14547a", "#14547a")
        ui.OUTLINE_BORDER = (CYAN, CYAN)
        ui.SUBTITLE_TEXT = ("#5b93aa", "#5b93aa")
        ui.WELCOME_MESSAGE = ("Hello, I'm Jarvis. Click the circle and talk, or type below. "
                              "I can also check your PC or tell you if something looks safe.")
        self._speak_until = self._hud_time = 0.0
        self._meter_tried = False
        self.meter = MicMeter()
        super().__init__()
        ctk.set_appearance_mode("dark")
        self._restyle()
        self.read_aloud.set(True)  # delete this line to start silent
        self._animate()
        self._fade_in(self)

    def _restyle(self):
        self.title("Jarvis")
        self.geometry("1180x760")
        self.minsize(1100, 620)
        self.quick_buttons[0].master.destroy()  # remove the quick-help row
        self.quick_buttons = []
        for widget in self.grid_slaves():
            if int(widget.grid_info()["row"]) != 2:
                widget.grid_configure(columnspan=2)
        self.grid_columnconfigure((0, 1), weight=1, uniform="half")
        self.title_label.master.configure(fg_color="transparent")
        self.title_label.configure(text="J.A.R.V.I.S.", text_color=CYAN)
        self.orb = Orb(self)
        self.orb.grid(row=2, column=1 - CHAT_COLUMN, rowspan=2, sticky="nsew",
                      padx=14, pady=(0, 14))
        self.orb.bind("<Button-1>", lambda event: self.on_mic())
        self.chat_area.configure(fg_color=PANEL, border_width=1, border_color=DIM)
        self.chat_area.grid(row=2, column=CHAT_COLUMN, sticky="nsew", padx=14, pady=(0, 6))
        # The text field, Send and Speak sit under the chat card only.
        self.entry.master.grid(row=3, column=CHAT_COLUMN, columnspan=1, sticky="ew")
        for button, text in ((self.safe_button, "🛡 Is this safe?"),
                             (self.check_button, "🖥 Check my PC"),
                             (self.show_button, "🎯 Show me"),
                             (self.new_chat_button, "✚ New chat"),
                             (self.history_button, "🕘 History"),
                             (self.send_button, "➤ Send")):
            button.configure(text=text, width=128)
        self.mic_button.configure(text="🎤 Speak")

    # ---------- effects on every screen ----------

    def _fade_in(self, window, alpha=0.0):
        if window.winfo_exists():
            window.attributes("-alpha", min(alpha, 1.0))
            if alpha < 1:
                window.after(25, lambda: self._fade_in(window, alpha + 0.1))

    def _decorate_popup(self):
        """Fade in the newest popup and run a scan line across its top."""
        popups = [w for w in self.winfo_children() if isinstance(w, ctk.CTkToplevel)]
        if not popups:
            return
        popup = popups[-1]
        line = tk.Canvas(popup, bg=DIM, height=3, highlightthickness=0)
        line.place(x=0, y=0, relwidth=1, height=3)
        beam = line.create_rectangle(0, 0, 0, 3, fill=CYAN, outline="")

        def scan():
            if line.winfo_exists():
                width = line.winfo_width()
                x = (time.monotonic() * 320) % (width + 120) - 120
                line.coords(beam, x, 0, x + 120, 3)
                line.after(FRAME_MS, scan)

        scan()
        self._fade_in(popup)

    def confirm(self, text, on_allow):
        super().confirm(text, on_allow)
        self._decorate_popup()

    def on_check_safety(self):
        existing = self.safety_popup
        super().on_check_safety()
        if self.safety_popup is not existing:
            self._decorate_popup()

    def add_message(self, text, sender, title=None):
        label = super().add_message(text, sender, title)
        label.master.configure(border_width=1,
                               border_color=CYAN if sender == "user" else DIM)
        return label

    def _check_for_reply(self):
        label = self.thinking_label
        super()._check_for_reply()
        if label is not None and self.thinking_label is None:
            self._type_out(label, label.cget("text"), 0)

    def _type_out(self, label, full, shown):
        if label.winfo_exists():
            label.configure(text=full[:shown] + ("▌" if shown < len(full) else ""))
            if shown < len(full):
                self.after(20, self._type_out, label, full, shown + 4)
            else:
                self._scroll_to_bottom()

    # ---------- voice state ----------

    def init_voice(self):
        super().init_voice()
        real_stop = self.speaker.stop

        def stop():
            self._speak_until = 0.0
            real_stop()

        self.speaker.stop = stop

    def speak(self, text):
        super().speak(text)
        if text and self.read_aloud.get() and not self.recording:
            self._speak_until = time.monotonic() + len(text.split()) / 2.7 + 0.5

    def _mic_idle(self):
        super()._mic_idle()
        self.mic_button.configure(text="🎤 Speak")

    # ---------- animation ----------

    def _animate(self):
        if self.recording:
            state = "listening"
            if not self._meter_tried:
                self._meter_tried = True
                self.meter.start()
            levels = self.meter.bands or _fake_levels(0.6)
        else:
            self._meter_tried = False
            if self.meter.stream is not None:
                self.meter.stop()
            if self.is_busy or self.transcribing:
                state, strength = "thinking", 0.2
            elif time.monotonic() < self._speak_until:
                state, strength = "speaking", 0.95
            else:
                state, strength = "idle", 0.07
            levels = _fake_levels(strength)
        self.orb.draw(state, levels)
        if time.monotonic() - self._hud_time > 1:
            self._hud_time = time.monotonic()
            self._update_hud()
        self._frame = self.after(FRAME_MS, self._animate)

    def _update_hud(self):
        text = time.strftime("%H:%M:%S")
        try:
            import psutil

            text += (f"\nProcessor {psutil.cpu_percent():.0f}%"
                     f"\nMemory {psutil.virtual_memory().percent:.0f}%")
        except Exception:  # noqa: BLE001 - the clock alone is fine
            pass
        self.orb.itemconfig(self.orb.hud, text=text)

    def _close_app(self):
        self.after_cancel(self._frame)
        self.meter.stop()
        super()._close_app()