"""The on-screen highlight for Desktop Guide's "Show me" feature.

Draws a borderless, always-on-top window with a pulsing red ring and an
arrow, pointing at one spot on the screen. It never reads or changes
anything else on the PC - it is just a picture on top of everything else.
It disappears on its own after a few seconds, or right away if clicked.
"""

import tkinter as tk

WINDOW_SIZE = 170          # the overlay window is this many pixels square
RING_RADIUS = 22           # the red circle's resting radius
PULSE_GROWTH = 10          # how much extra radius the pulse adds at its peak
PULSE_PERIOD_MS = 900      # one full pulse (grow then shrink) takes this long
PULSE_STEP_MS = 30         # how often the pulse redraws itself
RING_COLOR = "#e53935"     # the red used for the ring and the arrow
TRANSPARENT = "#010203"    # an unlikely color, used as the "see-through" key
AUTO_CLOSE_MS = 8000       # the highlight disappears on its own after this long


class ShowMeOverlay:
    """One highlight circle+arrow. Call close() to remove it early."""

    def __init__(self, root: tk.Tk, x: int, y: int):
        self._closed = False
        self._pulse_job = None
        self._close_job = None

        # Whether the arrow comes from above or below depends on which side
        # has more screen room, so it always points in from empty space
        # rather than off the edge of the screen.
        screen_h = root.winfo_screenheight()
        point_from_above = y > screen_h / 2

        half = WINDOW_SIZE // 2
        win_x = x - half
        win_y = (y - WINDOW_SIZE + 30) if point_from_above else (y - 30)

        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)        # no title bar or border
        self.window.attributes("-topmost", True)  # stays above every other window
        self.window.configure(bg=TRANSPARENT)
        self.window.attributes("-transparentcolor", TRANSPARENT)  # Windows-only
        self.window.geometry(f"{WINDOW_SIZE}x{WINDOW_SIZE}+{win_x}+{win_y}")

        self.canvas = tk.Canvas(
            self.window, width=WINDOW_SIZE, height=WINDOW_SIZE,
            bg=TRANSPARENT, highlightthickness=0,
        )
        self.canvas.pack()

        # Where the circle sits inside this small window (the target point).
        self.cx = half
        self.cy = (WINDOW_SIZE - 30) if point_from_above else 30

        self._draw_arrow(point_from_above)
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline=RING_COLOR, width=4)

        self.canvas.bind("<Button-1>", lambda event: self.close())
        self.window.bind("<Button-1>", lambda event: self.close())

        self._pulse(step=0)
        self._close_job = self.window.after(AUTO_CLOSE_MS, self.close)

    def _draw_arrow(self, point_from_above: bool):
        if point_from_above:
            start = (self.cx, 4)
            end = (self.cx, self.cy - RING_RADIUS - 14)
        else:
            start = (self.cx, WINDOW_SIZE - 4)
            end = (self.cx, self.cy + RING_RADIUS + 14)
        self.canvas.create_line(
            *start, *end, fill=RING_COLOR, width=4, arrow=tk.LAST, arrowshape=(14, 16, 6)
        )

    def _pulse(self, step: int):
        if self._closed:
            return
        steps_per_cycle = max(PULSE_PERIOD_MS // PULSE_STEP_MS, 1)
        progress = (step % steps_per_cycle) / steps_per_cycle  # 0.0 .. 1.0
        wave = 1 - abs(progress * 2 - 1)  # a triangle wave: a gentle pulse, not a tick
        radius = RING_RADIUS + PULSE_GROWTH * wave
        self.canvas.coords(
            self.ring, self.cx - radius, self.cy - radius,
            self.cx + radius, self.cy + radius,
        )
        self._pulse_job = self.window.after(PULSE_STEP_MS, lambda: self._pulse(step + 1))

    def close(self):
        if self._closed:
            return
        self._closed = True
        for job in (self._pulse_job, self._close_job):
            if job is not None:
                try:
                    self.window.after_cancel(job)
                except Exception:
                    pass
        try:
            self.window.destroy()
        except Exception:
            pass