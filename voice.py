"""Voice: record the microphone, turn speech into text, read answers aloud.

- Push-to-talk only. The microphone is open only between two button clicks.
- The recording stays in memory. It is never written to disk.
- The audio is sent to Groq to be turned into text.
This file has no window code. voice_ui.py does the buttons.
"""

import array
import io
import os
import queue
import subprocess
import sys
import threading
import wave

import actions
from assistant import (FriendlyError, _get_groq_client, _is_network_error,
                       _is_timeout, _status_code)

RATE = 16000            # samples per second, what Whisper likes
MAX_SECONDS = 60        # recording stops growing after this
MIN_SECONDS = 0.4
SILENT_PEAK = 500       # loudest sample below this means nobody spoke
DEFAULT_STT_MODEL = "whisper-large-v3-turbo"

NO_PACKAGE = ("Voice needs a small add-on. In a terminal type: pip install sounddevice "
              "and then restart me.")
NO_MIC = "I can't find a microphone. Plug one in, or check it in Settings, System, Sound."
MIC_BLOCKED = ("I couldn't use the microphone. Open Settings, then Privacy, then "
               "Microphone, and allow desktop apps to use it. Also close other apps "
               "that may be using it.")


class Recorder:
    def __init__(self):
        self._stream = None
        self._chunks = []
        self._size = 0

    def start(self):
        try:
            import sounddevice as sd
        except (ImportError, OSError) as error:
            actions.log.error("voice: sounddevice unavailable: %s", error)
            raise FriendlyError(NO_PACKAGE) from error

        self._chunks, self._size = [], 0

        def on_audio(data, frames, time_info, status):
            if self._size < RATE * 2 * MAX_SECONDS:
                self._chunks.append(bytes(data))
                self._size += len(data)

        try:
            sd.query_devices(kind="input")
        except Exception as error:  # noqa: BLE001
            actions.log.warning("voice: no microphone: %s", error)
            raise FriendlyError(NO_MIC) from error
        try:
            self._stream = sd.RawInputStream(samplerate=RATE, channels=1,
                                             dtype="int16", callback=on_audio)
            self._stream.start()
        except Exception as error:  # noqa: BLE001
            actions.log.warning("voice: can't open microphone: %s", error)
            self.stop()
            raise FriendlyError(MIC_BLOCKED) from error

    def stop(self) -> bytes:
        """Close the microphone and hand over the sound, keeping no copy."""
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as error:  # noqa: BLE001
                actions.log.warning("voice: closing microphone: %s", error)
        sound = b"".join(self._chunks)
        self._chunks, self._size = [], 0
        return sound


def check_sound(sound: bytes):
    """Return a friendly problem message, or None if there is something to send."""
    if len(sound) < RATE * 2 * MIN_SECONDS:
        return "That was very short. Click Speak, talk, then click Stop."
    samples = array.array("h", sound[: len(sound) // 2 * 2])
    peak = max(max(samples), -min(samples))
    if peak == 0:
        return "I got no sound at all. " + MIC_BLOCKED
    if peak < SILENT_PEAK:
        return "I didn't hear anything. Move closer to the microphone and try again."
    return None


def transcribe(sound: bytes) -> str:
    """Send the sound to Groq and return the words. Raises FriendlyError."""
    buffer = io.BytesIO()  # a WAV "file" that only exists in memory
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(sound)
    options = {
        "file": ("speech.wav", buffer.getvalue()),
        "model": os.getenv("STT_MODEL", "").strip() or DEFAULT_STT_MODEL,
    }
    language = os.getenv("STT_LANGUAGE", "en").strip()
    if language:
        options["language"] = language
    try:
        result = _get_groq_client().audio.transcriptions.create(**options)
        text = " ".join((result.text or "").split())
    except FriendlyError:
        raise
    except Exception as error:  # noqa: BLE001
        code = _status_code(error)
        actions.log.error("voice: transcription failed (%s): %s",
                          code, type(error).__name__)
        if code == 429:
            message = "I've listened a lot in a short time. Please wait a minute and try again."
        elif code in (401, 403):
            message = "Groq didn't accept the API key. Check GROQ_API_KEY in your .env file."
        elif code == 404:
            message = "The speech model wasn't found. Check STT_MODEL in your .env file."
        elif _is_timeout(error) or _is_network_error(error):
            message = "I can't reach the internet. Check your connection, or type instead."
        else:
            message = "I couldn't turn that into text. Please try again, or type instead."
        raise FriendlyError(message) from error
    finally:
        buffer.close()
    if not text:
        raise FriendlyError("I didn't catch any words. Please try again.")
    return text


def confirm_first() -> bool:
    return os.getenv("SPEECH_CONFIRM", "").strip().lower() in ("true", "1", "yes")


# ---------- reading aloud (built-in Windows voices) ----------

# A fixed script. The words to read arrive as input, never as part of the command.
_SPEAK_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$r = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), "
    "[System.Text.Encoding]::UTF8); "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$s.Speak($r.ReadToEnd())"
)


class Speaker:
    """Reads texts one after another in the background. stop() is immediate."""

    def __init__(self):
        self._texts = queue.Queue()
        self._process = None
        self._lock = threading.Lock()
        self._generation = 0  # goes up on stop(), so old texts are skipped
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str):
        if text and sys.platform == "win32":
            self._texts.put((self._generation, text[:2000]))

    def stop(self):
        with self._lock:
            self._generation += 1
            if self._process is not None and self._process.poll() is None:
                self._process.kill()

    def _run(self):
        while True:
            generation, text = self._texts.get()
            try:
                with self._lock:
                    if generation != self._generation:
                        continue
                    self._process = subprocess.Popen(
                        [actions._powershell(), "-NoProfile", "-NonInteractive",
                         "-Command", _SPEAK_SCRIPT],
                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, shell=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    process = self._process
                process.communicate(text.encode("utf-8"), timeout=180)
                if process.returncode and generation == self._generation:
                    actions.log.warning("voice: reading aloud failed (%s)", process.returncode)
            except Exception as error:  # noqa: BLE001
                actions.log.warning("voice: reading aloud: %s", error)
                self.stop()