"""Is the PC online, and get it back online when Wi-Fi dropped during sleep.

The laptop runs the watch on the phone's hotspot. Asleep (Modern Standby) it
loses the hotspot now and then and does not join it again until it wakes up:
on 2026-11-18 nothing was read from 01:42 to 12:22, the scheduled runs failing
one after another on DNS. So a run that finds no network asks Windows to join
the known Wi-Fi networks in range, and the time spent offline is kept, so the
phone is told once the watch is back (the listings found then may be hours old).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

STATE_FILE = Path(__file__).resolve().parent / "data" / "offline.json"
RECONNECT_WAIT = 30  # seconds given to Windows to join a network
# Offline for less than this is not worth a phone alert: one or two runs missed.
NOTICE_AFTER = 15 * 60


def _endpoint() -> tuple[str, int]:
    """The database's host and port: what a run needs first."""
    try:
        params = conninfo_to_dict(os.getenv("DATABASE_URL", "").strip())
        return params.get("host") or "ntfy.sh", int(params.get("port") or 5432)
    except Exception:
        return "ntfy.sh", 443


def online(timeout: float = 5) -> bool:
    try:
        with socket.create_connection(_endpoint(), timeout=timeout):
            return True
    except OSError:
        return False


def _netsh(*args: str) -> str:
    done = subprocess.run(
        ["netsh", "wlan", *args],
        capture_output=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return done.stdout.decode("oem", "replace")


def _names(text: str, label: str) -> list[str]:
    """Values of the lines "<label ...> : value" ("Profil Tous les utilisateurs : X", "SSID 1 : X")."""
    # Not \s after the colon: it would run on into the next line ("Profils sur l'interface Wi-Fi :").
    pattern = re.compile(rf"^[ \t]*{label}[^:\n]*:[ \t ]*(\S.*?)[ \t\r]*$", re.M | re.I)
    return [name for name in pattern.findall(text) if name]


def reconnect() -> str:
    """Ask Windows to join a known Wi-Fi network in range, and wait for it. What happened, for the log."""
    if sys.platform != "win32":
        return "pas sous Windows, rien tenté"
    try:
        known = _names(_netsh("show", "profiles"), r"(?:Profil|All User Profile|User Profile)")
        visible = set(_names(_netsh("show", "networks"), "SSID"))
        # Known networks in Windows' order of preference, those seen nearby first.
        tries = [name for name in known if name in visible] or known[:3]
        for name in tries:
            _netsh("connect", f"name={name}")
            deadline = time.time() + RECONNECT_WAIT
            while time.time() < deadline:
                time.sleep(3)
                if online():
                    return f"Wi-Fi reconnecté à {name}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"reconnexion Wi-Fi impossible ({type(exc).__name__}: {exc})"
    if not known:
        return "aucun réseau Wi-Fi connu"
    seen = ", ".join(sorted(visible)) or "aucun"
    return f"Wi-Fi non reconnecté (réseaux visibles : {seen})"


def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def went_offline(wifi: str) -> float:
    """Note that this run found no network (`wifi`: what reconnect() said); returns since when."""
    state = _state()
    since = state.setdefault("since", time.time())
    state.update(last=time.time(), wifi=wifi)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    return since


def offline_since() -> tuple[float, str] | None:
    """When the watch went offline and the last Wi-Fi attempt, if offline long enough to say so."""
    state = _state()
    since = state.get("since")
    if not since or state.get("last", since) - since + 5 * 60 < NOTICE_AFTER:
        return None
    return since, state.get("wifi") or ""


def back_online() -> None:
    STATE_FILE.unlink(missing_ok=True)
