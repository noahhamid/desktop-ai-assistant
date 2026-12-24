"""Starts Desktop Guide. Run with: python main.py"""

import ctypes
import sys
import traceback
from pathlib import Path


def _app_dir() -> Path:
    """Next to the .exe once packaged, else next to this file."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent


def _set_dpi_awareness():
    """So Show me points at the right spot on scaled displays."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass  # the app still works, the circle may just be slightly off


def main():
    _set_dpi_awareness()  # must happen before any window is created
    try:
        from jarvis import JarvisApp as DesktopGuideApp

        DesktopGuideApp().mainloop()
    except Exception:
        log = _app_dir() / "desktop_guide.log"
        with log.open("a", encoding="utf-8") as file:  # add to the log, don't wipe it
            file.write(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()