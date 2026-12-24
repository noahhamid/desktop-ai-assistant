"""Saved chats: one JSON file per chat in %APPDATA%\\DesktopGuide\\history.

Only what was shown in the chat is kept. Message text is never printed or
logged. This file has no window code. history_ui.py does the panel.
"""

import json
import os
import re
import tempfile
import time
import uuid
from pathlib import Path

import actions

MAX_CHATS = 50
MAX_FILE_BYTES = 5_000_000
TITLE_LENGTH = 40
MEMORY_MESSAGES = 30
_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")
_SECRET = re.compile(r"gsk_[A-Za-z0-9]{8,}|AIza[A-Za-z0-9_\-]{20,}")


def app_data() -> Path:
    # Outside the program folder, so rebuilding the .exe keeps the chats.
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "DesktopGuide"


def folder() -> Path:
    return app_data() / "history"


def clean(text: str) -> str:
    """Remove action tags and anything that looks like an API key."""
    text = actions._ANY_TAG.sub("", text or "").strip()
    return _SECRET.sub("[key removed]", text)


def safety_summary(reply: str) -> str:
    """The verdict only: the full answer may quote the pasted text."""
    first = (reply or "").strip().lower()
    for verdict in ("Looks safe", "Be careful", "Looks like a scam"):
        if first.startswith(verdict.lower()):
            return f"{verdict}. (The details of this safety check are not saved.)"
    return "(The answer to this safety check is not saved.)"


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def new_id() -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def _path(chat_id: str) -> Path:
    if not _ID.fullmatch(chat_id or ""):
        raise ValueError("bad chat id")
    return folder() / f"{chat_id}.json"


def _write_json(path: Path, data: dict):
    """Write a temp file first, then swap it in, so a crash can't half-write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def save(chat_id: str, messages: list, created: str) -> bool:
    """Write one chat. messages: [{"role", "text", "time", "title"?}]."""
    if not messages:
        return False
    first = next((m for m in messages if m["role"] == "user"), messages[0])
    title = " ".join(first["text"].split())[:TITLE_LENGTH] or "Chat"
    try:
        path = _path(chat_id)
        is_new = not path.exists()
        _write_json(path, {"version": 1, "title": title, "created": created,
                           "updated": now(), "messages": messages})
    except (OSError, ValueError, TypeError) as error:
        actions.log.warning("history: could not save (%s)", type(error).__name__)
        return False
    if is_new:
        prune(keep=chat_id)
    return True


def load(chat_id: str):
    """The chat as a dict, or None if it is missing, damaged or unreadable."""
    try:
        path = _path(chat_id)
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("too big")
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
        messages = [
            {"role": m["role"], "text": clean(m["text"]), "time": str(m.get("time", "")),
             **({"title": str(m["title"])} if m.get("title") else {})}
            for m in data["messages"]
            if m["role"] in ("user", "assistant") and isinstance(m["text"], str)
        ]
        return {"id": chat_id, "title": str(data["title"]), "created": str(data["created"]),
                "updated": str(data["updated"]), "messages": messages}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        # The name and kind of problem only, never what is inside.
        actions.log.warning("history: skipped %s.json (%s)", chat_id, type(error).__name__)
        return None


def list_chats() -> list:
    """Every readable chat, newest first."""
    try:
        ids = [p.stem for p in folder().glob("*.json") if _ID.fullmatch(p.stem)]
    except OSError as error:
        actions.log.warning("history: cannot list (%s)", type(error).__name__)
        return []
    chats = [chat for chat in map(load, ids) if chat]
    return sorted(chats, key=lambda c: (c["updated"], c["id"]), reverse=True)


def delete(chat_id: str) -> bool:
    try:
        _path(chat_id).unlink(missing_ok=True)
        return True
    except (OSError, ValueError) as error:
        actions.log.warning("history: could not delete (%s)", type(error).__name__)
        return False


def delete_all() -> bool:
    """Every chat file, including damaged ones and leftover temp files."""
    ok = True
    for pattern in ("*.json", "*.tmp"):
        for path in folder().glob(pattern):
            try:
                path.unlink()
            except OSError as error:
                ok = False
                actions.log.warning("history: could not delete (%s)", type(error).__name__)
    return ok


def prune(keep: str = ""):
    for chat in [c for c in list_chats() if c["id"] != keep][MAX_CHATS - 1:]:
        delete(chat["id"])


def memory_turns(messages: list) -> list:
    """The last messages in the shape assistant.py remembers them."""
    turns = []
    for message in messages[-MEMORY_MESSAGES:]:
        if not message["text"]:
            continue
        if turns and turns[-1]["role"] == message["role"]:
            turns[-1]["content"] += "\n" + message["text"]
        else:
            turns.append({"role": message["role"], "content": message["text"]})
    if turns and turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": "(An earlier chat)"})
    if turns and turns[-1]["role"] == "user":
        turns.append({"role": "assistant", "content": "Noted."})
    return turns


# ---------- the "Save history" switch ----------


def load_setting() -> bool:
    """The remembered switch; before it is ever touched, SAVE_HISTORY in .env."""
    try:
        with open(app_data() / "settings.json", encoding="utf-8") as file:
            value = json.load(file)["save_history"]
        if isinstance(value, bool):
            return value
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as error:
        actions.log.warning("history: settings unreadable (%s)", type(error).__name__)
    return os.getenv("SAVE_HISTORY", "true").strip().lower() not in ("false", "0", "no", "off")


def save_setting(on: bool):
    try:
        _write_json(app_data() / "settings.json", {"save_history": bool(on)})
    except OSError as error:
        actions.log.warning("history: could not save the setting (%s)", type(error).__name__)