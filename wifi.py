"""List nearby Wi-Fi networks. Read only: never connects, never reads passwords.

Network names are chosen by strangers. They are only ever shown as plain text:
never sent to the AI, never logged, never treated as a request.
"""

import os
import re
import subprocess
import sys
import unicodedata

import actions

MAX_NETWORKS = 15
TIMEOUT_SECONDS = 8

NO_ADAPTER = "I couldn't find a Wi-Fi adapter on this computer."
WIFI_OFF = ("Wi-Fi is turned off. Turn off Airplane mode and switch Wi-Fi on "
            "(click the network icon near the clock), then ask again.")
NEEDS_LOCATION = ("Windows blocked the scan because Location is off. Open Settings, "
                  "Privacy & security, Location, turn it on (also for desktop apps), "
                  "then ask again.")
TOO_SLOW = "Windows took too long to list the networks. Please try again in a moment."
FAILED = "I couldn't get the list of Wi-Fi networks."

# The only two commands this file can run. Nothing is ever added to them.
# "mode=bssid" is needed because without it netsh shows no signal strength.
_NETWORKS = ("wlan", "show", "networks", "mode=bssid")
_CONNECTED = ("wlan", "show", "interfaces")


class WifiProblem(Exception):
    pass


def _netsh(arguments: tuple) -> str:
    netsh = os.path.join(actions._system_dir(), "netsh.exe")
    done = subprocess.run([netsh, *arguments], capture_output=True, shell=False,
                          timeout=TIMEOUT_SECONDS,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return done.stdout.decode("oem", errors="replace")


def clean_name(name: str) -> str:
    """Remove invisible and control characters that could disguise a name."""
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    return name.strip()[:32]


def problem_in(output: str):
    """The friendly message for a netsh error, or None."""
    text = output.lower()
    if "location" in text:
        return NEEDS_LOCATION
    if "powered down" in text or "software off" in text or "hardware off" in text:
        return WIFI_OFF
    if "no wireless interface" in text or "wlansvc" in text:
        return NO_ADAPTER
    return None


def connected_name(output: str) -> str:
    match = re.search(r"^\s*SSID\s*:\s?(.*)$", output, re.MULTILINE)
    return clean_name(match.group(1)) if match else ""


def parse_networks(output: str) -> list:
    """[{name, signal, secured}], strongest first. secured is None if unknown."""
    networks, current = [], None
    for line in output.splitlines():
        start = re.match(r"^SSID\s+\d+\s*:(.*)$", line)
        if start:
            current = {"name": clean_name(start.group(1)), "signal": 0, "secured": None}
            networks.append(current)
            continue
        if current is None or ":" not in line:
            continue
        key, value = (part.strip().lower() for part in line.split(":", 1))
        if key == "authentication":
            # "Enhanced Open" (OWE) also needs no password.
            current["secured"] = not (value == "open" or value.startswith("owe"))
        elif key == "encryption" and value == "wep":
            current["secured"] = True
        elif key == "signal":
            number = re.match(r"(\d{1,3})\s*%", value)
            if number:
                current["signal"] = max(current["signal"], int(number.group(1)))
    return sorted(networks, key=lambda n: n["signal"], reverse=True)


def format_list(networks: list, connected: str) -> str:
    mine = [n for n in networks if connected and n["name"] == connected]
    shown = (mine + [n for n in networks if n not in mine])[:MAX_NETWORKS]
    shown.sort(key=lambda n: n["signal"], reverse=True)
    lines = []
    for network in shown:
        line = f"{network['name'] or 'Hidden network'}  -  signal {network['signal']}%  -  "
        line += {True: "Secured", False: "Not secure (no password)",
                 None: "Security unknown"}[network["secured"]]
        if connected and network["name"] == connected:
            line += "  (you are connected)"
        lines.append(line)
    if len(networks) > len(shown):
        lines.append(f"...and {len(networks) - len(shown)} weaker ones.")
    return "\n".join(lines)


def list_wifi():
    """Return (True, list text) or (False, friendly problem)."""
    if sys.platform != "win32":
        return False, "Listing Wi-Fi networks only works on Windows."
    try:
        output = _netsh(_NETWORKS)
        networks = parse_networks(output)
        if not networks:
            problem = problem_in(output)
            if problem is None:
                state = _netsh(_CONNECTED)
                problem = problem_in(state) or (
                    "I don't see any networks right now. Click the Wi-Fi icon near the "
                    "clock to make Windows look again, then ask me.")
            actions.log.info("list_wifi: no list (%s)", problem.split(".")[0])
            return False, problem
        try:
            connected = connected_name(_netsh(_CONNECTED))
        except Exception as error:  # noqa: BLE001 - the list is still useful
            actions.log.warning("list_wifi: connected network unknown: %s", type(error).__name__)
            connected = ""
    except subprocess.TimeoutExpired:
        actions.log.warning("list_wifi: timed out")
        return False, TOO_SLOW
    except Exception as error:  # noqa: BLE001
        actions.log.error("list_wifi failed: %s", type(error).__name__)
        return False, FAILED
    actions.log.info("list_wifi: showed %d networks", min(len(networks), MAX_NETWORKS))
    return True, format_list(networks, connected)