"""Starts the Desktop Guide app. Run this file."""

import sys
import traceback
from pathlib import Path

# A windowed .exe has no console, so print() would otherwise go nowhere.
# Send it to a log file next to the .exe instead, before anything else loads.
if getattr(sys, "frozen", False):
    app_dir = Path(sys.executable).parent
else:
    app_dir = Path(__file__).parent

log_file = open(app_dir / "desktop_guide.log", "a", encoding="utf-8")
sys.stdout = log_file
sys.stderr = log_file
print("\n----- Desktop Guide starting -----", file=sys.stderr)

from ui import DesktopGuideApp  # noqa: E402 - must come after the log redirect


if __name__ == "__main__":
    try:
        app = DesktopGuideApp()
        app.mainloop()
    except Exception:
        # No console means a crash here would otherwise vanish with no trace.
        traceback.print_exc()
        try:
            import tkinter.messagebox as messagebox
            messagebox.showerror(
                "Desktop Guide",
                "Desktop Guide hit a problem and had to close.\n"
                "Details were saved to desktop_guide.log in the app's folder.",
            )
        except Exception:
            pass