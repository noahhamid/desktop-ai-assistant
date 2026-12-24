"""The list of installed apps, and the rules for which ones may be opened.

- Names come only from the Start Menu, the Store app list, a few fixed Windows
  tools and apps.json. A path from the AI is never used.
- Every app is "normal" (opens), "system" (Allow / Cancel first) or
  "blocked" (never opens).
- Scanning uses one fixed PowerShell script. Nothing is put into it.
"""

import json
import ntpath
import os
import re
import subprocess
import sys
import threading

import actions

log = actions.log

# ---------- the rules ----------

_SCRIPT_TYPES = ("bat", "cmd", "ps1", "vbs", "vbe", "js", "jse", "wsf", "hta", "scr", "msi")
_SCRIPT_IN_TEXT = re.compile(r"\.(" + "|".join(_SCRIPT_TYPES) + r")(?![a-z0-9])", re.IGNORECASE)

# Command windows, script runners, the registry and interactive language shells.
_BLOCKED_PROGRAMS = {
    "cmd", "powershell", "powershell_ise", "pwsh", "wt", "windowsterminal", "openconsole",
    "conhost", "bash", "git-bash", "git-cmd", "wsl", "ubuntu", "regedit", "regedt32", "reg",
    "wscript", "cscript", "mshta", "msiexec", "rundll32", "python", "pythonw", "py", "node",
}
_BLOCKED_NAMES = re.compile(
    r"\b(command prompt|cmd|powershell|terminal|registry|regedit|wscript|cscript|mshta|mmc|"
    r"bash|wsl|ubuntu|debian|kali linux|install|installer|uninstall|uninstaller|setup)\b|^run$",
    re.IGNORECASE)
_INSTALLER_PROGRAM = re.compile(r"unins|uninst|setup|install", re.IGNORECASE)
_BLOCKED_STORE_IDS = re.compile(r"terminal|powershell|canonical|debian|kali", re.IGNORECASE)

# Windows tools: (name, file in System32). These ask before opening.
SYSTEM_TOOLS = (
    ("Task Manager", "taskmgr.exe"), ("Control Panel", "control.exe"),
    ("Device Manager", "devmgmt.msc"), ("Disk Cleanup", "cleanmgr.exe"),
    ("Services", "services.msc"), ("Event Viewer", "eventvwr.msc"),
    ("Resource Monitor", "resmon.exe"), ("System Information", "msinfo32.exe"),
)
_SYSTEM_NAMES = {name.lower() for name, _ in SYSTEM_TOOLS}
_SYSTEM_FILES = {file for _, file in SYSTEM_TOOLS} | {"eventvwr.exe"}

REFUSAL = ("I won't open {name}. Command windows, the registry, script files and installers "
           "can change or damage your computer, so I always refuse them.")


def classify(name: str, target: str = "", arguments: str = "", store_id: str = ""):
    """Return "normal", "system", "blocked" or None (not an app at all)."""
    file = ntpath.basename(target or "").lower()
    stem, extension = ntpath.splitext(file)
    if _BLOCKED_NAMES.search(name.strip()) or _BLOCKED_STORE_IDS.search(store_id):
        return "blocked"
    if extension.lstrip(".") in _SCRIPT_TYPES or _SCRIPT_IN_TEXT.search(arguments or ""):
        return "blocked"
    if stem in _BLOCKED_PROGRAMS or _INSTALLER_PROGRAM.search(stem):
        return "blocked"
    if any(re.search(rf"\b{word}(\.exe)?\b", arguments or "", re.IGNORECASE)
           for word in ("cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "msiexec")):
        return "blocked"
    # Management consoles: only the known Windows ones, never custom ones.
    if extension == ".msc" or stem == "mmc":
        console = file if extension == ".msc" else ntpath.basename(
            (arguments or "").strip().strip('"')).lower()
        return "system" if console in _SYSTEM_FILES else "blocked"
    if extension not in ("", ".exe"):
        return None  # a help page, a text file and so on
    if file in _SYSTEM_FILES or name.lower() in _SYSTEM_NAMES:
        return "system"
    if not target and not store_id:
        return "system"  # we can't see what this shortcut does, so ask first
    return "normal"


# ---------- matching names ----------

_VENDORS = {"microsoft", "google", "mozilla", "adobe", "apache", "windows"}
_ALIASES = {"vscode": "vs code"}


def normalise(name: str) -> str:
    name = " ".join(re.findall(r"[a-z0-9+#]+", (name or "").lower()))
    return _ALIASES.get(name, name)


def _consume(wanted: list, words: list) -> bool:
    """Each typed word is a word, the start of one (3+ letters), or initials."""
    if not wanted:
        return True
    if not words:
        return False
    first = wanted[0]
    if first == words[0] or (len(first) >= 3 and words[0].startswith(first)):
        if _consume(wanted[1:], words[1:]):
            return True
    count = len(first)
    if 2 <= count <= len(words) and first == "".join(w[0] for w in words[:count]):
        return _consume(wanted[1:], words[count:])
    return False


def matches(query: str, name: str) -> bool:
    wanted, words = normalise(query).split(), normalise(name).split()
    if len("".join(wanted)) < 2:
        return False
    while words:
        if _consume(wanted, words):
            return True
        if words[0] not in _VENDORS:  # only a maker's name may be skipped
            return False
        words = words[1:]
    return False


# ---------- apps.json ----------


def load_config(folder=None):
    """Read apps.json. Returns (extra entries, blocked names). Bad items are skipped."""
    path = os.path.join(str(folder or actions._base), "apps.json")
    allowed, blocked = [], set()
    if not os.path.isfile(path):
        return allowed, blocked
    try:
        if os.path.getsize(path) > 100_000:
            raise ValueError("file is too big")
        with open(path, encoding="utf-8-sig") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("the top level must be { }")
    except (OSError, ValueError) as error:
        log.warning("apps.json ignored: %s", error)
        return allowed, blocked

    names = data.get("extra_blocked", [])
    for name in names if isinstance(names, list) else []:
        if isinstance(name, str) and normalise(name):
            blocked.add(normalise(name))
        else:
            log.warning("apps.json ignored blocked entry: %r", name)

    extra = data.get("extra_allowed", {})
    for name, target in (extra.items() if isinstance(extra, dict) else []):
        ok = (isinstance(target, str) and normalise(name) and len(name) <= 60
              and os.path.isabs(target) and not target.startswith(("\\\\", "//"))
              and target.lower().endswith(".exe") and os.path.isfile(target))
        level = classify(name, os.path.realpath(target)) if ok else None
        if level in ("normal", "system") and classify(name, target) != "blocked":
            allowed.append({"name": name, "kind": "exe", "path": target, "level": level})
        else:
            log.warning("apps.json ignored allowed entry %r: %r", name, target)
    return allowed, blocked


# ---------- scanning ----------

_SCAN_SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "$shell = New-Object -ComObject WScript.Shell; "
    "$folders = [Environment]::GetFolderPath('CommonPrograms'), "
    "[Environment]::GetFolderPath('Programs'); "
    "$all = @(Get-ChildItem -Path $folders -Filter *.lnk -Recurse -ErrorAction SilentlyContinue "
    "| ForEach-Object { $l = $shell.CreateShortcut($_.FullName); "
    "[pscustomobject]@{ kind='lnk'; name=$_.BaseName; path=$_.FullName; "
    "target=$l.TargetPath; args=$l.Arguments } }); "
    "$all += @(Get-StartApps -ErrorAction SilentlyContinue | Where-Object { $_.AppID -like '*!*' } "
    "| ForEach-Object { [pscustomobject]@{ kind='store'; name=$_.Name; path=$_.AppID } }); "
    "ConvertTo-Json -InputObject $all -Compress"
)


def _run_scan() -> list:
    if sys.platform != "win32":
        return []
    done = subprocess.run(
        [actions._powershell(), "-NoProfile", "-NonInteractive", "-Command", _SCAN_SCRIPT],
        capture_output=True, encoding="utf-8", errors="replace", timeout=45, shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(done.stdout or "[]")


def build_catalog(rows: list, extra: list, blocked: set) -> dict:
    """Turn scan rows into {normalised name: entry}. The first one wins."""
    catalog = {}
    if sys.platform == "win32":
        for name, file in SYSTEM_TOOLS:
            catalog[normalise(name)] = {
                "name": name, "kind": "exe", "level": "system",
                "path": os.path.join(actions._system_dir(), file)}
    for entry in extra:
        catalog.setdefault(normalise(entry["name"]), entry)
    for row in rows:
        name, kind, path = row.get("name") or "", row.get("kind"), row.get("path") or ""
        store_id = path if kind == "store" else ""
        if kind == "store" and not re.fullmatch(r"[\w.\-]+![\w.\-]+", path):
            continue
        level = classify(name, row.get("target") or "", row.get("args") or "", store_id)
        key = normalise(name)
        if level and key:
            old = catalog.get(key)
            if old is None:
                catalog[key] = {"name": name, "kind": kind, "path": path, "level": level}
            elif level == "blocked":  # same name twice: the careful answer wins
                old["level"] = "blocked"
    for key, entry in catalog.items():
        if key in blocked:
            entry["level"] = "blocked"
    return catalog


_catalog, _user_blocked = {}, set()
_ready = threading.Event()
_scan_lock = threading.Lock()


def refresh():
    """Scan again. Slow (a few seconds), so call it off the main thread."""
    global _catalog, _user_blocked
    with _scan_lock:
        try:
            extra, _user_blocked = load_config()
            try:
                rows = _run_scan()
            except Exception as error:  # noqa: BLE001
                log.error("app scan failed: %s", error)
                rows = []
            _catalog = build_catalog(rows if isinstance(rows, list) else [rows],
                                     extra, _user_blocked)
            log.info("app list: %d entries", len(_catalog))
        finally:
            _ready.set()


def start_scan():
    threading.Thread(target=refresh, daemon=True).start()


def find(query: str) -> list:
    """Cached matches. An exact name wins; otherwise every close match."""
    key = normalise(query)
    if key in _catalog:
        return [_catalog[key]]
    return [entry for entry in _catalog.values() if matches(query, entry["name"])]


def is_known(query: str) -> bool:
    """Quick check, without scanning, for the direct "open ..." commands."""
    return bool(actions.app_key(query) or find(query) or _BLOCKED_NAMES.search(query.strip()))


def resolve(query: str):
    """Return ("refused"|"none", message), ("builtin", key) or ("apps", [entries])."""
    query = (query or "").strip()[:80]
    _ready.wait(timeout=60)
    built_in = actions.app_key(query)
    key = normalise(query)
    blocked_by_user = key in _user_blocked or (
        built_in and any(actions.app_key(name) == built_in for name in _user_blocked))
    if _BLOCKED_NAMES.search(query) or blocked_by_user:
        log.warning("open_app refused: %r", query)
        return "refused", REFUSAL.format(name=query) if not blocked_by_user else (
            f"{query} is on your blocked list in apps.json, so I won't open it.")
    if built_in:
        return "builtin", built_in
    found = find(query)
    if not found:
        log.info("open_app %r not found, scanning again", query)
        refresh()
        found = find(query)
    usable = [entry for entry in found if entry["level"] != "blocked"]
    if usable:
        return "apps", sorted(usable, key=lambda e: e["name"].lower())[:8]
    if found:
        log.warning("open_app refused: %r", query)
        return "refused", REFUSAL.format(name=found[0]["name"])
    log.info("open_app %r: no match", query)
    return "none", f"Sorry, I couldn't find an app called {query} on this computer."


def launch(entry: dict) -> str:
    """Open one entry from the catalog (never a path from anywhere else)."""
    if entry not in _catalog.values() or entry["level"] == "blocked":
        log.warning("launch refused: %r", entry.get("name"))
        return "I can't open that. Please ask me again."
    target = entry["path"]
    if entry["kind"] == "store":
        target = "shell:AppsFolder\\" + target
    try:
        os.startfile(target)  # noqa: S606 - from the scan or checked apps.json
        log.info("opened app %r: %s", entry["name"], target)
        return f"I opened {entry['name']}."
    except OSError as error:
        log.error("open app %r failed: %s", entry["name"], error)
        return f"Windows couldn't open {entry['name']}."