"""Read-aloud engines: windows (built in), edge (online) and piper (offline).

The text to speak goes in through standard input or a library call. It is
never part of a command line or script, and it is never logged.
"""

import asyncio
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

import actions
import history
import voice

ENGINES = ("windows", "edge", "piper")
DEFAULT_EDGE_VOICE = "en-US-AriaNeural"
MAX_CHARS = 2000
EDGE_TIMEOUT = 20
PIPER_TIMEOUT = 60
TEMP_PREFIX = "dg_tts_"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOTICES = {
    "edge": "The online voice didn't work (check the internet), so I'm using the Windows voice.",
    "piper": "The Piper voice didn't work (check its paths in .env), so I'm using the Windows voice.",
}

# Fixed scripts. The chosen voice arrives in DG_VOICE, the words on standard input.
_SPEAK_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$r = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), "
    "[System.Text.Encoding]::UTF8); "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "if ($env:DG_VOICE) { try { $s.SelectVoice($env:DG_VOICE) } catch {} }; "
    "$s.Speak($r.ReadToEnd())"
)
_LIST_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() "
    "| Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name }"
)


def clean_for_speech(text: str) -> str:
    """Plain words only: no hidden tags, Markdown or control characters."""
    text = re.sub(r"\[(?:ACTION|SHOW):[^\n]*\]", " ", text or "", flags=re.IGNORECASE)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)          # [words](link)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|>|[-*+\u2022])\s+", "", text)  # headings, bullets
    text = re.sub(r"(\*\*|__|~~|`|\*)", "", text)
    text = "".join(" " if unicodedata.category(c).startswith("C") else c for c in text)
    return " ".join(text.split())[:MAX_CHARS]


# ---------- settings: the picker's choice wins over .env ----------


def _settings_file() -> Path:
    return history.app_data() / "voice.json"


def settings() -> tuple:
    """(engine, voice name)."""
    engine = os.getenv("TTS_ENGINE", "windows").strip().lower()
    name = os.getenv("TTS_VOICE", "").strip()
    try:
        with open(_settings_file(), encoding="utf-8") as file:
            saved = json.load(file)
        engine, name = str(saved["engine"]), str(saved["voice"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as error:
        actions.log.warning("tts: saved voice unreadable (%s)", type(error).__name__)
    return (engine if engine in ENGINES else "windows"), name


def save_settings(engine: str, name: str):
    try:
        history._write_json(_settings_file(), {"engine": engine, "voice": name})
    except OSError as error:
        actions.log.warning("tts: could not save the voice (%s)", type(error).__name__)


def piper_files(name: str = "") -> tuple:
    """(piper.exe, model.onnx) from .env. Raises FileNotFoundError."""
    program = Path(os.getenv("PIPER_PATH", "").strip().strip('"') or "missing")
    if program.is_dir():
        program = program / "piper.exe"
    model_setting = os.getenv("PIPER_MODEL", "").strip().strip('"')
    model = Path(model_setting) if model_setting else program.parent / "missing"
    if model.is_dir():
        model = next(iter(sorted(model.glob("*.onnx"))), model / "missing")
    if name:  # a voice picked from the same folder
        picked = model.parent / f"{Path(name).name}.onnx"
        model = picked if picked.is_file() else model
    for needed in (program, model, Path(f"{model}.json")):
        if not needed.is_file():
            raise FileNotFoundError(needed.name)
    return str(program), str(model)


def list_voices(engine: str) -> list:
    """Voice names for one engine. Slow for edge, so call it off the main thread."""
    if engine == "windows":
        done = subprocess.run(
            [actions._powershell(), "-NoProfile", "-NonInteractive", "-Command", _LIST_SCRIPT],
            capture_output=True, text=True, errors="replace", timeout=20, shell=False,
            creationflags=_NO_WINDOW)
        return [line.strip() for line in done.stdout.splitlines() if line.strip()]
    if engine == "edge":
        import edge_tts

        voices = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), EDGE_TIMEOUT))
        return sorted(v["ShortName"] for v in voices
                      if v["ShortName"].startswith(("en-", "am-")))
    model = Path(piper_files()[1])
    return sorted(p.stem for p in model.parent.glob("*.onnx"))


class Speaker:
    """Reads texts one after another in the background. stop() is immediate."""

    def __init__(self):
        self._texts = queue.Queue()
        self.notices = queue.Queue()  # friendly messages for the window to show
        self._told = set()
        self._process = None
        self._lock = threading.Lock()
        self._generation = 0
        for old in Path(tempfile.gettempdir()).glob(TEMP_PREFIX + "*"):
            self._delete(str(old))  # left behind if the app was closed mid-sentence
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str):
        text = clean_for_speech(text)
        if text and sys.platform == "win32":
            self._texts.put((self._generation, text))

    def stop(self):
        with self._lock:
            self._generation += 1
            if self._process is not None and self._process.poll() is None:
                self._process.kill()

    def _stale(self, generation: int) -> bool:
        return generation != self._generation

    def _run(self):
        while True:
            generation, text = self._texts.get()
            if self._stale(generation):
                continue
            engine, name = settings()
            try:
                if engine == "edge":
                    self._edge(generation, text, name)
                elif engine == "piper":
                    self._piper(generation, text, name)
                else:
                    self._windows(generation, text, name)
                continue
            except Exception as error:  # noqa: BLE001
                if self._stale(generation):
                    continue
                actions.log.warning("tts: %s failed (%s)", engine, type(error).__name__)
            if engine != "windows":
                if engine not in self._told:
                    self._told.add(engine)
                    self.notices.put(NOTICES[engine])
                try:
                    self._windows(generation, text, "")
                except Exception as error:  # noqa: BLE001
                    actions.log.warning("tts: windows failed (%s)", type(error).__name__)

    def _start(self, generation: int, command: list, **options):
        """Start a program, unless Stop was pressed meanwhile."""
        with self._lock:
            if self._stale(generation):
                return None
            self._process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, shell=False, creationflags=_NO_WINDOW, **options)
            return self._process

    def _feed(self, generation: int, process, text: str, timeout: int):
        if process is None:
            return
        try:
            process.communicate(text.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        if process.returncode and not self._stale(generation):
            raise RuntimeError(f"exit code {process.returncode}")

    def _windows(self, generation: int, text: str, name: str):
        process = self._start(
            generation,
            [actions._powershell(), "-NoProfile", "-NonInteractive", "-Command", _SPEAK_SCRIPT],
            env={**os.environ, "DG_VOICE": name})
        self._feed(generation, process, text, 180)

    def _piper(self, generation: int, text: str, name: str):
        program, model = piper_files(name)
        path = self._temp(".wav")
        try:
            process = self._start(generation,
                                  [program, "--model", model, "--output_file", path],
                                  cwd=os.path.dirname(program))
            self._feed(generation, process, text + "\n", PIPER_TIMEOUT)
            if not self._stale(generation):
                if os.path.getsize(path) == 0:
                    raise RuntimeError("no sound made")
                self._play(generation, path, "waveaudio")
        finally:
            self._delete(path)

    def _edge(self, generation: int, text: str, name: str):
        sound = asyncio.run(self._download(generation, text, name or DEFAULT_EDGE_VOICE))
        if not sound or self._stale(generation):
            return
        path = self._temp(".mp3")
        try:
            Path(path).write_bytes(sound)
            self._play(generation, path, "mpegvideo")
        finally:
            self._delete(path)

    async def _download(self, generation: int, text: str, name: str) -> bytes:
        import edge_tts

        async def fetch():
            sound = bytearray()
            async for part in edge_tts.Communicate(text, name).stream():
                if part["type"] == "audio":
                    sound.extend(part["data"])
            if not sound:
                raise RuntimeError("no sound received")
            return bytes(sound)

        task = asyncio.ensure_future(fetch())
        deadline = time.monotonic() + EDGE_TIMEOUT
        while not task.done():
            if self._stale(generation) or time.monotonic() > deadline:
                task.cancel()
                if self._stale(generation):
                    return b""
                raise TimeoutError
            await asyncio.sleep(0.05)
        return task.result()

    def _play(self, generation: int, path: str, kind: str):
        """Windows' built-in player (MCI). All its commands come from this thread."""

        def send(command: str) -> str:
            reply = ctypes.create_unicode_buffer(128)
            code = ctypes.windll.winmm.mciSendStringW(command, reply, 127, None)
            if code:
                raise RuntimeError(f"player error {code}")
            return reply.value

        send(f'open "{path}" type {kind} alias dg_voice')  # our own temp file name
        try:
            send("play dg_voice")
            while not self._stale(generation) and send("status dg_voice mode") == "playing":
                time.sleep(0.05)
        finally:
            send("close dg_voice")

    @staticmethod
    def _temp(suffix: str) -> str:
        handle, path = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=suffix)
        os.close(handle)
        return path

    @staticmethod
    def _delete(path: str):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            actions.log.warning("tts: temp file not deleted (%s)", type(error).__name__)