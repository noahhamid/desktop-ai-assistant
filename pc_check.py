"""Reads a few facts about this PC for Desktop Guide's "Check my PC" button.

Everything here only READS information. Nothing is changed, deleted or
closed. Call read_pc_info() from a background thread: it takes a few seconds.
"""

import os
import socket
import sys
import time

# Windows has a C: drive; on other systems we look at the main drive instead.
DISK_PATH = "C:\\" if os.name == "nt" else "/"
DISK_NAME = "C:" if os.name == "nt" else "the main drive"

# Servers that answer instantly, used only to see if the internet is reachable.
# We just open a connection and close it again. No data is sent or received.
INTERNET_TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 53))
INTERNET_TIMEOUT_S = 3  # give up on each server after 3 seconds
CPU_SAMPLE_S = 1        # watch the processor for one second

# When does a number count as a problem?
DISK_LOW_PERCENT = 10    # less than 10% of the drive free ...
DISK_LOW_GB = 15         # ... or less than 15 GB free
RAM_HIGH_PERCENT = 85    # more than 85% of memory in use
CPU_HIGH_PERCENT = 85    # processor more than 85% busy
SLOW_INTERNET_MS = 500   # a reply slower than this counts as "slow"

GB = 1024 ** 3

MSG_NO_PSUTIL = (
    "I'm missing a small add-on called 'psutil' that I need to check your PC. "
    "Please open a terminal, type: pip install psutil  and then restart the app."
)


class PCCheckError(Exception):
    """A problem with a friendly message that can be shown in the chat."""


def _import_psutil():
    """Load psutil only when needed, so the app still starts without it."""
    try:
        import psutil
    except ImportError as error:
        raise PCCheckError(MSG_NO_PSUTIL) from error
    return psutil


def _log_failure(what: str, error: Exception) -> None:
    print(f"[pc_check] couldn't read {what}: {type(error).__name__}: {error}",
          file=sys.stderr)


def _read_disk(psutil):
    try:
        usage = psutil.disk_usage(DISK_PATH)
        return {
            "total_gb": usage.total / GB,
            "free_gb": usage.free / GB,
            "free_percent": usage.free / usage.total * 100,
        }
    except Exception as error:  # noqa: BLE001 - one failure must not stop the rest
        _log_failure("the disk", error)
        return None


def _read_ram(psutil):
    try:
        memory = psutil.virtual_memory()
        return {
            "total_gb": memory.total / GB,
            "available_gb": memory.available / GB,
            "used_percent": memory.percent,
        }
    except Exception as error:  # noqa: BLE001
        _log_failure("the memory", error)
        return None


def _read_cpu(psutil):
    try:
        return psutil.cpu_percent(interval=CPU_SAMPLE_S)
    except Exception as error:  # noqa: BLE001
        _log_failure("the processor", error)
        return None


def _read_internet() -> dict:
    """Try to reach a public server. Works = True means the internet is up."""
    for host, port in INTERNET_TARGETS:
        started = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=INTERNET_TIMEOUT_S):
                pass
        except OSError:
            continue  # no answer: try the next server
        return {"works": True, "ms": round((time.perf_counter() - started) * 1000)}
    return {"works": False, "ms": None}


def read_pc_info() -> dict:
    """Read the disk, memory, processor and internet. Takes a few seconds."""
    psutil = _import_psutil()
    return {
        "disk": _read_disk(psutil),
        "ram": _read_ram(psutil),
        "cpu_percent": _read_cpu(psutil),
        "internet": _read_internet(),
    }


def report_lines(info: dict) -> list:
    """One plain sentence per check, each ending with a simple verdict."""
    lines = []

    disk = info["disk"]
    if disk is None:
        lines.append(f"Free space on {DISK_NAME}: could not be read.")
    else:
        low = disk["free_percent"] < DISK_LOW_PERCENT or disk["free_gb"] < DISK_LOW_GB
        lines.append(
            f"Free space on {DISK_NAME}: {disk['free_gb']:.1f} GB free out of "
            f"{disk['total_gb']:.0f} GB ({disk['free_percent']:.0f}% free) - "
            f"{'running low' if low else 'looks fine'}"
        )

    ram = info["ram"]
    if ram is None:
        lines.append("Memory (RAM): could not be read.")
    else:
        full = ram["used_percent"] > RAM_HIGH_PERCENT
        lines.append(
            f"Memory (RAM): {ram['used_percent']:.0f}% in use "
            f"({ram['available_gb']:.1f} GB free out of {ram['total_gb']:.1f} GB) - "
            f"{'very full' if full else 'looks fine'}"
        )

    cpu = info["cpu_percent"]
    if cpu is None:
        lines.append("Processor (CPU): could not be read.")
    else:
        busy = cpu > CPU_HIGH_PERCENT
        lines.append(
            f"Processor (CPU): {cpu:.0f}% busy right now - "
            f"{'very busy' if busy else 'looks fine'}"
        )

    internet = info["internet"]
    if not internet["works"]:
        lines.append(
            f"Internet: could not connect (no answer within {INTERNET_TIMEOUT_S} "
            "seconds) - possible problem"
        )
    elif internet["ms"] > SLOW_INTERNET_MS:
        lines.append(
            f"Internet: working, but slow (reply took about {internet['ms']} "
            "milliseconds) - slow"
        )
    else:
        lines.append(
            f"Internet: working (reply took about {internet['ms']} milliseconds) - "
            "looks fine"
        )

    return lines


def report_for_ai(info: dict) -> str:
    """The numbers as a short list, ready to be sent to the AI."""
    return "\n".join(f"- {line}" for line in report_lines(info))


def plain_summary(info: dict) -> str:
    """A simple text summary, shown when no AI is available."""
    return (
        "The AI helper isn't available right now, so here are the plain "
        "results of your PC check:\n\n"
        + report_for_ai(info)
        + "\n\nTip: press Check my PC again in a minute, and I'll explain "
        "what these mean."
    )