"""Command-line test for the "Show me" highlight, without running the full app.

Usage:
    python test_show.py wifi
    python test_show.py start

Prints exactly what screen_locator found (or why it didn't, with a full
traceback if something broke), then opens the same highlight overlay the
real app would show, for about 8 seconds.
"""

import sys
import traceback

import tkinter as tk

import screen_locator
from overlay import AUTO_CLOSE_MS, ShowMeOverlay


def main():
    if len(sys.argv) != 2:
        print("Usage: python test_show.py <target>")
        print(f"Targets: {', '.join(screen_locator.TARGETS)}")
        return

    target = sys.argv[1].strip().lower()
    if target not in screen_locator.TARGETS:
        print(f"'{target}' isn't a known target.")
        print(f"Targets: {', '.join(screen_locator.TARGETS)}")
        return

    print(f"Looking for '{target}'...")
    try:
        result = screen_locator.locate_debug(target)
    except Exception:
        # locate_debug() is not supposed to raise, but if it somehow does,
        # this test shows the full traceback instead of hiding it.
        print("locate_debug() raised an exception instead of handling it:")
        traceback.print_exc()
        return

    print(f"  point:  {result['point']}")
    print(f"  method: {result['method']}")
    print(f"  error:  {result['error']}")
    if result["traceback"]:
        print("  traceback:")
        print(result["traceback"])

    if result["point"] is None:
        print("No position found, so no overlay will be shown.")
        return

    x, y = result["point"]["x"], result["point"]["y"]
    print(f"Showing the overlay at ({x}, {y}) for about "
          f"{AUTO_CLOSE_MS // 1000} seconds, or until you click it...")

    # Same DPI awareness main.py sets for the real app, so this test points
    # at the same spot the locator just measured.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception as error:
                print(f"Couldn't set DPI awareness: {error}")

    root = tk.Tk()
    root.withdraw()  # this test has no main window, only the overlay
    ShowMeOverlay(root, x, y)
    root.mainloop()


if __name__ == "__main__":
    main()