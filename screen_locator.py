"""Finds where to draw the "Show me" highlight on the Windows taskbar.

Read only: this module only ever reads information about on-screen controls
through Windows UI Automation. It never sends a click, a key press, or any
other input, and it never changes anything on the user's PC.

locate(target) returns {"x": int, "y": int} in physical screen pixels (the
caller must have already turned on DPI awareness - see main.py), or None if
no good position could be found. The caller treats None as "say nothing":
no overlay, no error message.

locate_debug(target) does the same lookup but returns full detail (point,
method, error, traceback), for test_show.py and for the app's own logging.
"""

import ctypes
import sys
import traceback

TARGETS = (
    "start", "search", "wifi", "volume", "battery",
    "clock", "notifications", "show_hidden_icons",
)

# What to look for inside the taskbar for each target. AutomationIds are
# tried first (they stay the same across languages and Windows versions);
# name_contains is the fallback, matched case-insensitively against
# whatever text Windows gives that control (which can include live status,
# e.g. "Battery 82% remaining, plugged in").
_ELEMENT_HINTS = {
    "start": {
        "automation_ids": {"StartButton"},
        "name_contains": ("start",),
    },
    "search": {
        "automation_ids": {"SearchIconButton", "SearchButton"},
        "name_contains": ("search",),
    },
    "wifi": {
        "automation_ids": {"NetworkSystemTrayIcon"},
        "name_contains": ("wi-fi", "wifi", "wireless", "network", "ethernet"),
    },
    "volume": {
        "automation_ids": {"VolumeSystemTrayIcon"},
        "name_contains": ("volume", "speakers", "audio"),
    },
    "battery": {
        "automation_ids": {"PowerSystemTrayIcon"},
        "name_contains": ("battery", "power"),
    },
    "clock": {
        "automation_ids": {"TrayClockWClass"},
        "name_contains": ("clock", "date and time"),
    },
    "notifications": {
        "automation_ids": {"NotificationCenterButton"},
        "name_contains": ("notification", "action center"),
    },
    "show_hidden_icons": {
        "automation_ids": {"SystrayNotifyChevron", "NotifyIconChevron"},
        "name_contains": ("show hidden icons", "hidden icons"),
    },
}

# Last-resort guesses, used only when the real element can't be found.
# Rough pixel offsets from the taskbar's own corners, for the common case
# of a taskbar docked along the bottom of the screen.
_ESTIMATE_FROM_LEFT = {"start": 25, "search": 90}
_ESTIMATE_FROM_RIGHT = {
    "show_hidden_icons": 185,
    "wifi": 150,
    "volume": 115,
    "battery": 85,
    "notifications": 55,
    "clock": 35,
}


def _find_taskbar_hwnd():
    """The taskbar's window handle, found via a direct Win32 API call.

    This is more reliable than walking the UI Automation tree down from the
    desktop root, since the right search depth for that walk isn't always
    the same across Windows versions and setups. FindWindowW only reads
    window information; it does not click, focus, or change anything.
    """
    hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
    return hwnd if hwnd else None


def locate(target: str):
    """Best-effort screen position for `target`. Never raises."""
    return locate_debug(target)["point"]


def locate_debug(target: str) -> dict:
    """Same lookup as locate(), but with full detail for debugging.

    Returns a dict:
      point:      {"x": int, "y": int} or None
      method:     "element" (the real control was found), "estimate" (a
                  guess from the taskbar's size and side), or None
      error:      a short description of the problem, or None
      traceback:  the full traceback text, or None

    Never raises - any problem is captured in error/traceback instead, and
    every step along the way is printed, not just failures.
    """
    result = {"point": None, "method": None, "error": None, "traceback": None}

    if target not in TARGETS:
        result["error"] = f"'{target}' is not a known target: {', '.join(TARGETS)}"
        print(f"[screen_locator] {result['error']}", file=sys.stderr)
        return result

    if sys.platform != "win32":
        result["error"] = "this feature only works on Windows"
        print(f"[screen_locator] {result['error']}", file=sys.stderr)
        return result

    try:
        import uiautomation as auto
    except Exception as error:  # noqa: BLE001
        result["error"] = f"couldn't import uiautomation: {error}"
        result["traceback"] = traceback.format_exc()
        print(f"[screen_locator] {result['error']}", file=sys.stderr)
        return result

    try:
        print(f"[screen_locator] looking for '{target}'...", file=sys.stderr)

        hwnd = _find_taskbar_hwnd()
        if not hwnd:
            result["error"] = (
                "couldn't find the taskbar window (Shell_TrayWnd) - "
                "is Explorer running normally?"
            )
            print(f"[screen_locator] {result['error']}", file=sys.stderr)
            return result
        print(f"[screen_locator] taskbar window handle: {hwnd}", file=sys.stderr)

        taskbar = auto.ControlFromHandle(hwnd)
        if taskbar is None:
            result["error"] = (
                "found the taskbar window, but UI Automation couldn't read it - "
                "try running this from a normal (non-administrator) terminal"
            )
            print(f"[screen_locator] {result['error']}", file=sys.stderr)
            return result

        point = _find_element(taskbar, target)
        if point is not None:
            print(f"[screen_locator] found '{target}' as a real element at "
                  f"({point['x']}, {point['y']})", file=sys.stderr)
            result["point"] = point
            result["method"] = "element"
            return result

        print(f"[screen_locator] no exact element for '{target}', estimating...",
              file=sys.stderr)
        point = _estimate(taskbar, target)
        if point is not None:
            print(f"[screen_locator] estimated '{target}' at "
                  f"({point['x']}, {point['y']})", file=sys.stderr)
            result["point"] = point
            result["method"] = "estimate"
        else:
            result["error"] = "no exact element and no safe estimate (unusual taskbar layout)"
            print(f"[screen_locator] {result['error']}", file=sys.stderr)
        return result
    except Exception as error:  # noqa: BLE001 - this feature must never crash the app
        result["error"] = f"{type(error).__name__}: {error}"
        result["traceback"] = traceback.format_exc()
        print(f"[screen_locator] gave up on '{target}': {result['error']}", file=sys.stderr)
        return result


def _find_element(taskbar, target):
    """Look for the real control by walking the taskbar's own elements."""
    hints = _ELEMENT_HINTS[target]
    for control in _walk(taskbar, max_depth=6):
        try:
            automation_id = control.AutomationId
            name = control.Name or ""
            rect = control.BoundingRectangle
        except Exception:
            continue
        if not rect or rect.width() <= 0 or rect.height() <= 0:
            continue
        if automation_id in hints["automation_ids"]:
            return _center(rect)
        lowered = name.lower()
        if any(needle in lowered for needle in hints["name_contains"]):
            return _center(rect)
    return None


def _walk(control, max_depth):
    """Depth-first walk of a control and its children. Read only."""
    stack = [(control, 0)]
    while stack:
        node, depth = stack.pop()
        yield node
        if depth >= max_depth:
            continue
        try:
            children = node.GetChildren()
        except Exception:
            children = []
        for child in reversed(children):
            stack.append((child, depth + 1))


def _center(rect):
    return {"x": (rect.left + rect.right) // 2, "y": (rect.top + rect.bottom) // 2}


def _estimate(taskbar, target):
    """A rough guess from the taskbar's own position, used only when the
    exact element can't be found (a different Windows version or language,
    for example). Only handles a taskbar docked at the bottom, which is the
    default and by far the most common setup; a left/right-docked taskbar
    is left alone rather than guessed badly.
    """
    rect = taskbar.BoundingRectangle
    if not rect or rect.width() <= 0 or rect.height() <= 0:
        return None

    is_horizontal = rect.width() >= rect.height()
    if not is_horizontal:
        return None

    y = (rect.top + rect.bottom) // 2

    if target in _ESTIMATE_FROM_LEFT:
        x = rect.left + _ESTIMATE_FROM_LEFT[target]
    elif target in _ESTIMATE_FROM_RIGHT:
        x = rect.right - _ESTIMATE_FROM_RIGHT[target]
    else:
        return None

    if x <= rect.left or x >= rect.right:
        return None
    return {"x": x, "y": y}