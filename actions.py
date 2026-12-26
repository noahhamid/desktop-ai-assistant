"""Action mode: the only things Desktop Guide is allowed to DO on this PC.

Safety rules:
- Fixed allowlist (ALLOWED_ACTIONS). Anything else is ignored.
- Commands are fixed. Text from the AI or the user is never put into one.
- shell=True is never used.
- The app never runs as administrator. Only one network fix is elevated, by UAC.
- Everything is written to desktop_guide.log.

This file has no window code. action_ui.py does the buttons and popups.
"""

import ctypes
import ipaddress
import logging
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from pathlib import Path

# ---------- logging ----------

_base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
log = logging.getLogger("desktop_guide")
log.setLevel(logging.INFO)
if not log.handlers:
    try:
        handler = logging.FileHandler(_base / "desktop_guide.log", encoding="utf-8")
    except OSError:  # read-only folder: keep the app working
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)

# ---------- the allowlist and the hidden tag ----------

NETWORK_FIXES = ("flush_dns", "renew_ip", "restart_wifi_adapter")
SETTINGS_PAGES = {
    "wifi": "ms-settings:network-wifi",
    "saved_networks": "ms-settings:network-wifisettings",
    "proxy": "ms-settings:network-proxy",
    "network": "ms-settings:network-status",
}
ALLOWED_ACTIONS = ("find_file", "open_file", "network_diagnose",
                   "network_fix", "open_settings", "open_app", "open_website",
                   "youtube_search", "google_search", "list_wifi",
                   "youtube_play")

_TAG_AT_END = re.compile(r"\[ACTION:\s*(\w+)\s*(?:\|\s*([^\n]*?))?\s*\]\s*$", re.IGNORECASE)
_ANY_TAG = re.compile(r"\[ACTION:[^\n]*\]", re.IGNORECASE)


def split_action(text: str):
    """Return (visible text, (name, argument) or None).

    Every tag is removed from the text. An action only counts if it is the
    one and only tag, at the very end, and on the allowlist.
    """
    stripped = (text or "").strip()
    action = None
    match = _TAG_AT_END.search(stripped)
    if match and stripped.upper().count("[ACTION:") == 1:
        name = match.group(1).lower()
        argument = (match.group(2) or "").strip()
        if name in ALLOWED_ACTIONS:
            action = (name, argument)
        else:
            log.warning("ignored unknown action %r", name)
        stripped = stripped[: match.start()]
    return _ANY_TAG.sub("", stripped).strip(), action


# The person's own words must show they want this kind of thing.
_INTENT = {
    "find_file": r"find|where|search|look|locate",
    "open_file": r"open|launch|view",
    "network_diagnose": r"internet|wi-?fi|network|online|connect|dns|check|diagnos",
    "network_fix": r"fix|repair|flush|renew|restart|reset|yes|ok|okay|sure|do it|go ahead",
    "open_settings": r"wi-?fi|network|proxy|forget|connect|settings|yes|ok|okay|open",
    "open_app": r"open|launch|start|run",
    "open_website": r"open|go to|visit|take me",
    "youtube_search": r"youtube",
    "youtube_play": r"youtube|play|watch|video",
    "google_search": r"google|search|look up",
    "list_wifi": r"wi-?fi|networks?",
}
MAX_ACTION_MESSAGE = 200  # longer messages look pasted, so they can't trigger actions


def block_reason(name: str, user_message: str, pasted: bool):
    """Why this action must not run, or None if it may."""
    if pasted or "\n" in user_message or len(user_message) > MAX_ACTION_MESSAGE:
        return "Pasted or very long text can't start actions. Please type a short request."
    pattern = _INTENT.get(name)
    if pattern is None:
        return "That isn't something I'm allowed to do."
    if not re.search(rf"\b(?:{pattern})", user_message, re.IGNORECASE):
        return "I wasn't sure you asked me to do that, so I didn't. Please ask me directly."
    return None


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _system_dir() -> str:
    """C:\\Windows\\System32, asked from Windows itself (not from PATH)."""
    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buffer, 260)
    return buffer.value


def _powershell() -> str:
    return os.path.join(_system_dir(), "WindowsPowerShell", "v1.0", "powershell.exe")


# ---------- finding files ----------

MAX_RESULTS = 20
SEARCH_SECONDS = 10
_FOLDER_IDS = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}
_SKIP_FOLDERS = {"node_modules", "__pycache__", "venv", "appdata"}
_found_paths = set()  # the only paths that may ever be opened (this session)


def _known_folder(name: str) -> Path:
    """The real folder, even if OneDrive has moved it."""
    if sys.platform == "win32":
        try:
            guid = ctypes.create_string_buffer(uuid.UUID(_FOLDER_IDS[name]).bytes_le, 16)
            result = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(
                    guid, 0, None, ctypes.byref(result)) == 0:
                path = Path(result.value)
                ctypes.windll.ole32.CoTaskMemFree(result)
                return path
        except Exception as error:  # noqa: BLE001
            log.warning("known folder %s failed: %s", name, error)
    return Path.home() / name


def search_folders() -> list:
    folders = []
    for name in _FOLDER_IDS:
        path = _known_folder(name)
        # A folder moved to the top of a drive would mean searching the whole drive.
        if path.is_dir() and path != Path(path.anchor):
            folders.append(path)
    return folders


def _is_link(path: str) -> bool:
    """Shortcuts to other folders (symlinks, junctions) are not followed."""
    try:
        info = os.lstat(path)
    except OSError:
        return True
    mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == mount_point


def find_files(query: str):
    """Search by file name only. Returns (paths, ran_out_of_time). Read only."""
    words = query.casefold().replace("*", " ").split()
    if len("".join(words)) < 2:
        return [], False
    deadline = time.monotonic() + SEARCH_SECONDS
    results, timed_out = [], False
    for top in search_folders():
        for folder, subfolders, files in os.walk(top):
            if time.monotonic() > deadline:
                timed_out = True
                break
            subfolders[:] = [
                d for d in subfolders
                if not d.startswith(".") and d.casefold() not in _SKIP_FOLDERS
                and not _is_link(os.path.join(folder, d))
            ]
            for name in files:
                if all(word in name.casefold() for word in words):
                    path = os.path.join(folder, name)
                    if path not in results:
                        results.append(path)
                        _found_paths.add(path)
                    if len(results) >= MAX_RESULTS:
                        log.info("find_file: %d results (cap)", len(results))
                        return results, False
        if timed_out:
            break
    log.info("find_file: %d results, timed_out=%s", len(results), timed_out)
    return results, timed_out


def forget_results():
    _found_paths.clear()


# ---------- opening files ----------

BLOCKED_TYPES = {
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".scr", ".com", ".lnk",
    ".pif", ".reg", ".hta", ".wsf", ".wsh", ".vbe", ".jse", ".jar", ".cpl",
    ".msp", ".scf", ".url", ".psm1", ".msc",
}
_DOUBLE_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}\.[A-Za-z0-9]{1,5}$")


def check_open(path: str):
    """Return ("ok" | "confirm" | "refuse", message for the user)."""
    path = (path or "").strip().strip('"')
    if path not in _found_paths:
        log.warning("open refused, not from a search: %r", path)
        return "refuse", "I can only open files from my own search results. Ask me to find it first."
    if not os.path.isfile(path):
        return "refuse", "I can't find that file any more. It may have been moved or deleted."
    name = os.path.basename(path).rstrip(". ")
    real = os.path.realpath(path).rstrip(". ")
    for candidate in (name, real):
        kind = os.path.splitext(candidate)[1].lower()
        if kind in BLOCKED_TYPES:
            log.warning("open refused, program or script: %r", path)
            return "refuse", (f"I won't open {kind} files. They are programs or scripts "
                              "that can change your computer, and some are harmful.")
    if _DOUBLE_EXTENSION.search(name):
        return "confirm", ("This file name has two endings. That is sometimes a trick to "
                           f"disguise a file.\n\n{path}")
    return "ok", ""


def open_file(path: str) -> str:
    """Open a file. The caller must have run check_open() first."""
    if check_open(path)[0] == "refuse":
        return check_open(path)[1]
    try:
        os.startfile(path)  # noqa: S606 - Windows only, path is from our own search
        log.info("opened %r", path)
        return "I opened the file."
    except Exception as error:  # noqa: BLE001
        log.error("open failed %r: %s", path, error)
        return "Windows couldn't open that file. There may be no app for this kind of file."


def show_in_folder(path: str) -> str:
    if path not in _found_paths:
        return "I can only show files from my own search results."
    try:
        explorer = os.path.join(os.path.dirname(_system_dir()), "explorer.exe")
        # A single command line, still no shell. Explorer needs this exact
        # quoting, and Windows file names can never contain a quote mark.
        subprocess.Popen(f'"{explorer}" /select,"{path}"', shell=False)
        log.info("showed in folder %r", path)
        return ""
    except Exception as error:  # noqa: BLE001
        log.error("show in folder failed %r: %s", path, error)
        return "I couldn't open the folder."


# ---------- opening apps (fixed list only) ----------

# name: (title, start menu protocol, program name, places it is usually installed)
_PROGRAMS = "%ProgramFiles%", "%ProgramFiles(x86)%", "%LOCALAPPDATA%"
APPS = {
    "chrome": ("Google Chrome", None, "chrome.exe",
               [p + r"\Google\Chrome\Application\chrome.exe" for p in _PROGRAMS]),
    "edge": ("Microsoft Edge", None, "msedge.exe",
             [p + r"\Microsoft\Edge\Application\msedge.exe" for p in _PROGRAMS]),
    "firefox": ("Firefox", None, "firefox.exe",
                [p + r"\Mozilla Firefox\firefox.exe" for p in _PROGRAMS]),
    "excel": ("Excel", None, "excel.exe", []),
    "word": ("Word", None, "winword.exe", []),
    "powerpoint": ("PowerPoint", None, "powerpnt.exe", []),
    "notepad": ("Notepad", None, None, [r"%SystemRoot%\System32\notepad.exe"]),
    "calculator": ("Calculator", "calculator:", None, [r"%SystemRoot%\System32\calc.exe"]),
    "file_explorer": ("File Explorer", None, None, [r"%SystemRoot%\explorer.exe"]),
    "settings": ("Settings", "ms-settings:", None, []),
    "paint": ("Paint", None, "mspaint.exe",
              [r"%LOCALAPPDATA%\Microsoft\WindowsApps\mspaint.exe",
               r"%SystemRoot%\System32\mspaint.exe"]),
}
_APP_ALIASES = {
    "google chrome": "chrome", "microsoft edge": "edge", "mozilla firefox": "firefox",
    "microsoft excel": "excel", "microsoft word": "word", "ms word": "word",
    "microsoft powerpoint": "powerpoint", "power point": "powerpoint",
    "note pad": "notepad", "calc": "calculator", "explorer": "file_explorer",
    "file explorer": "file_explorer", "ms paint": "paint",
}


def app_key(name: str):
    """The fixed-list name for what was typed, or None."""
    name = " ".join((name or "").lower().split())
    name = _APP_ALIASES.get(name, name)
    return name if name in APPS else None


def _app_path(program: str):
    """Look in the Windows "App Paths" list of installed programs."""
    import winreg

    key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{program}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = os.path.expandvars(winreg.QueryValue(hive, key).strip().strip('"'))
        except OSError:
            continue
        if path.lower().endswith(".exe") and os.path.isfile(path):
            return path
    return None


def open_app(name: str) -> str:
    key = app_key(name)
    if key is None:
        log.warning("open_app refused, not on the list: %r", name)
        return "I can only open: " + ", ".join(app[0] for app in APPS.values()) + "."
    title, protocol, program, places = APPS[key]
    if sys.platform != "win32":
        return "Opening apps only works on Windows."
    targets = [protocol] if protocol else []
    if program:
        targets.append(_app_path(program))
    for place in places:
        path = os.path.expandvars(place)
        if os.path.lexists(path):
            targets.append(path)
    for target in filter(None, targets):
        try:
            os.startfile(target)  # noqa: S606 - from the fixed list above only
            log.info("open_app %s: %s", key, target)
            return f"I opened {title}."
        except OSError as error:
            log.warning("open_app %s failed with %s: %s", key, target, error)
    log.info("open_app %s: not found", key)
    return f"I couldn't find {title} on this computer. It may not be installed."


# ---------- websites and searches ----------


def check_url(url: str):
    """Return a safe http or https address, or None."""
    url = (url or "").strip()
    if not url or "\\" in url or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    # "youtube.com" without http in front is fine; "javascript:..." is not.
    if re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?([/?#].*)?$", url):
        url = "https://" + url
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port  # raises ValueError if the port is nonsense
    except ValueError:
        return None
    # "@" can disguise where a link really goes: https://bank.com@bad.site
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return None
    return url


def site_was_named(url: str, user_message: str) -> bool:
    """Did the person's own words mention this website?"""
    labels = (urllib.parse.urlsplit(url).hostname or "").split(".")
    if len(labels) < 2:
        return False
    main = labels[-2]
    if main in ("co", "com", "org", "net", "edu", "gov", "ac") and len(labels) > 2:
        main = labels[-3]
    return main in user_message.lower().replace(" ", "")


def open_website(url: str) -> str:
    safe = check_url(url)
    if safe is None:
        log.warning("open_website refused")
        return "I can only open normal web addresses that start with http or https."
    try:
        opened = webbrowser.open(safe)
    except Exception as error:  # noqa: BLE001
        log.error("open_website failed: %s", error)
        opened = False
    log.info("open_website %s: %s", urllib.parse.urlsplit(safe).hostname,
             "opened" if opened else "failed")
    return "I opened it in your browser." if opened else "I couldn't open your browser."


_SEARCHES = {
    "youtube_search": ("YouTube", "https://www.youtube.com/results?search_query="),
    "google_search": ("Google", "https://www.google.com/search?q="),
}


def web_search(name: str, text: str) -> str:
    title, address = _SEARCHES[name]
    text = (text or "").strip()
    if not text:
        return f"Tell me what to search for on {title}."
    log.info("%s", name)  # not the search words
    result = open_website(address + urllib.parse.quote_plus(text))
    return f"I searched {title} for \"{text}\"." if result.startswith("I opened") else result


# ---------- network check (read only) ----------

_ADAPTER_SCRIPT = (
    "Get-NetAdapter -Physical | ForEach-Object "
    "{ 'ADAPTER|' + $_.Name + '|' + $_.Status }; "
    "Get-NetIPConfiguration | Where-Object { $_.IPv4Address } | ForEach-Object "
    "{ 'IP|' + $_.InterfaceAlias + '|' + $_.IPv4Address[0].IPAddress + '|' + "
    "$_.IPv4DefaultGateway.NextHop }"
)


def _run(command: list, timeout: int = 8) -> str:
    """Run one fixed command without a shell or a window. "" if it failed."""
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, errors="replace",
            timeout=timeout, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return done.stdout or ""
    except Exception as error:  # noqa: BLE001
        log.warning("check command failed: %s", error)
        return ""


def _ping(address: str) -> bool:
    ping = os.path.join(_system_dir(), "ping.exe")
    # "TTL=" only appears in a real reply; the exit code alone can mislead.
    return "TTL=" in _run([ping, "-n", "2", "-w", "1500", address]).upper()


def _dns_works(timeout: int = 5) -> bool:
    result = []

    def look_up():
        try:
            socket.getaddrinfo("www.microsoft.com", 443)
            result.append(True)
        except OSError:
            pass

    worker = threading.Thread(target=look_up, daemon=True)
    worker.start()
    worker.join(timeout)
    return bool(result)


def diagnose_network() -> str:
    """A plain text report. Changes nothing."""
    if sys.platform != "win32":
        return "The network check only works on Windows."
    output = _run([_powershell(), "-NoProfile", "-NonInteractive", "-Command",
                   _ADAPTER_SCRIPT], timeout=15)
    lines, gateway = [], None
    for row in output.splitlines():
        parts = row.strip().split("|")
        if parts[0] == "ADAPTER" and len(parts) == 3:
            lines.append(f"Network adapter {parts[1]}: {parts[2]}")
        elif parts[0] == "IP" and len(parts) == 4:
            lines.append(f"Current IP on {parts[1]}: {parts[2]}")
            try:
                gateway = gateway or str(ipaddress.ip_address(parts[3]))
            except ValueError:
                pass
    if not lines:
        lines.append("Adapter and IP information: could not be read")
    if gateway:
        answer = "yes" if _ping(gateway) else "no reply (some routers ignore this test)"
        lines.append(f"Router (default gateway {gateway}) reachable: {answer}")
    else:
        lines.append("Router (default gateway): none found")
    lines.append(f"Internet reachable (ping 8.8.8.8): {'yes' if _ping('8.8.8.8') else 'no'}")
    lines.append(f"Website names can be looked up (DNS): {'yes' if _dns_works() else 'no'}")
    report = "\n".join(lines)
    log.info("network_diagnose:\n%s", report)
    return report


# ---------- network fixes (one UAC prompt each) ----------

FIX_DESCRIPTIONS = {
    "flush_dns": "Clear the saved list of website addresses (flush DNS). "
                 "Your files and settings are not touched.",
    "renew_ip": "Ask your router for a new network address (renew IP). "
                "Your internet may stop for a few seconds.",
    "restart_wifi_adapter": "Turn your Wi-Fi adapter off and on again. "
                            "You will be offline for a few seconds.",
}
_RESTART_WIFI = (
    "$a = Get-NetAdapter -Physical | Where-Object "
    "{ $_.PhysicalMediaType -match '802.11' }; "
    "if (-not $a) { exit 2 }; "
    "$a | Restart-NetAdapter -Confirm:$false -ErrorAction Stop"
)


def _fix_command(fix: str):
    """The fixed program and parameters for each allowed fix."""
    ipconfig = os.path.join(_system_dir(), "ipconfig.exe")
    if fix == "flush_dns":
        return ipconfig, "/flushdns"
    if fix == "renew_ip":
        return ipconfig, "/renew"
    if fix == "restart_wifi_adapter":
        return _powershell(), f'-NoProfile -NonInteractive -Command "{_RESTART_WIFI}"'
    raise ValueError("not an allowed fix")


def _run_elevated(program: str, parameters: str, timeout_s: int = 60):
    """Run ONE program as administrator through UAC.

    Returns its exit code, "cancelled", "timeout" or "failed".
    """
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.windll.ole32.CoInitializeEx(None, 0x2 | 0x4)

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x100  # give us the process handle; finish before returning
    info.lpVerb = "runas"      # this is what shows the UAC prompt
    info.lpFile = program
    info.lpParameters = parameters
    info.nShow = 0             # hidden window

    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return "cancelled" if ctypes.get_last_error() == 1223 else "failed"
    if not info.hProcess:
        return "failed"
    try:
        if kernel32.WaitForSingleObject(info.hProcess, timeout_s * 1000) != 0:
            return "timeout"
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)


def run_fix(fix: str) -> str:
    """Run one allowed fix (after the user pressed Allow). Returns a message."""
    if fix not in NETWORK_FIXES:
        return "That isn't a fix I'm allowed to run."
    if sys.platform != "win32":
        return "Network fixes only work on Windows."
    log.info("network_fix %s: asking for admin permission", fix)
    try:
        result = _run_elevated(*_fix_command(fix))
    except Exception as error:  # noqa: BLE001
        log.error("network_fix %s error: %s", fix, error)
        result = "failed"
    log.info("network_fix %s: result %r", fix, result)
    if result == 0:
        return "Done. Wait a few seconds, then try the internet again."
    if result == "cancelled":
        return "That's okay. You chose not to allow it, so nothing was changed."
    if result == "timeout":
        return "This is taking longer than usual. Wait a minute, then check your internet."
    if result == 2 and fix == "restart_wifi_adapter":
        return "I couldn't find a Wi-Fi adapter on this computer."
    return "The fix didn't work. Restarting your computer is a safe thing to try next."


def open_settings(page: str) -> str:
    """Open one fixed Settings page. Changes nothing by itself."""
    uri = SETTINGS_PAGES.get(page)
    if uri is None:
        return "I don't have that settings page."
    try:
        os.startfile(uri)
        log.info("opened settings %s", uri)
        return "I opened the Settings page for you. I haven't changed anything."
    except Exception as error:  # noqa: BLE001
        log.error("settings failed %s: %s", uri, error)
        return "I couldn't open Settings. Click Start, then Settings, then Network."