"""Read-only Orca installation and Bambu setup hints. Also runs isolated in studio."""

import json
import os
import re
import stat
import subprocess
import tempfile
import time
from itertools import islice
from pathlib import Path

SNAPSHOT = "desktop-plugins.json"
LIMIT = 64
SETUP_HINTS = {"wizard", "stealth", "panel", "cloud", "home", "network"}
DIALOGS = {
    "Login": "login", "Preferences": "preferences", "Setup Wizard": "wizard",
    "Configuration Wizard": "wizard", "Downloading Bambu Network Plug-in": "download",
    "OrcaSlicer": "prompt",
}
DISPLAY = (1360, 864)  # docker/desktop.sh


def _object(path, fresh=False, *, preferences=False):
    # Treat both the desktop volume and the wire as untrusted. Never block on a pipe.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            limit = 1048576 if preferences else 65536
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                return {}
            if fresh and not -5 <= time.time() - info.st_mtime <= 30:
                return {}
            data = os.read(fd, limit + 1)
            if len(data) > limit:
                return {}
            if preferences:
                # Some Orca builds append a checksum comment after the JSON.
                data = data.split(b"\n# MD5 checksum ", 1)[0]
            obj = json.loads(data.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        finally:
            os.close(fd)
    except (OSError, ValueError, RecursionError):
        return {}


def _bambu_hint(config):
    # Preferences may contain private machine data. Only a fixed step name leaves studio.
    prefs = _object(config / "OrcaSlicer.conf", preferences=True)
    app = prefs.get("app")
    if not isinstance(app, dict):
        return None
    guide = prefs.get("firstguide")
    if isinstance(guide, dict) and guide.get("finish") in (False, "false", "0"):
        return "wizard"
    if app.get("stealth_mode") in (True, "true", "1"):
        return "stealth"
    if app.get("hide_login_side_panel") in (True, "true", "1"):
        return "panel"
    providers = app.get("cloud_providers")
    # A new 2.5.4 profile can finish setup without writing cloud_providers.
    if providers is None and isinstance(guide, dict) and guide.get("finish") in (True, "true", "1"):
        return "cloud"
    if isinstance(providers, str):
        if "bbl" not in providers.split(";"):
            return "cloud"
        if app.get("installed_networking") in (False, "false", "0"):
            return "network"
        return "home"
    return None


def _bounds(value):
    # Also validate snapshots from a separate, potentially older studio container.
    if isinstance(value, list) and len(value) == 4 and all(type(n) is int for n in value):
        x, y, w, h = value
        if 0 <= x < x + w <= DISPLAY[0] and 0 <= y < y + h <= DISPLAY[1]:
            return value
    return None


def _active_window():
    # The main window can be anywhere, including behind a modal. Never export
    # window titles (they can include project names), IDs or any window contents.
    try:
        result = subprocess.run(
            ["xdotool", "getactivewindow", "getwindowname", "getwindowgeometry", "--shell"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=1,
        )
        match = re.fullmatch(
            rb"([^\r\n]+)\nWINDOW=\d+\nX=(-?\d{1,5})\nY=(-?\d{1,5})\n"
            rb"WIDTH=(\d{1,5})\nHEIGHT=(\d{1,5})\nSCREEN=0\n?",
            result.stdout,
        )
        if result.returncode or not match:
            return None, None
        title = match[1].decode("utf-8", "replace")
        dialog = DIALOGS.get(title)
        if not dialog and not title.endswith(" - OrcaSlicer"):
            return None, None
        x, y, w, h = map(int, match.groups()[1:])
        # Openbox decorates dialogs. xdotool includes a second frame offset
        # on some builds. Include the title bar and clamp to the visible screen.
        left, top = max(0, x - (4 if dialog else 0)), max(0, y - (52 if dialog else 0))
        right, bottom = min(DISPLAY[0], x + w + 2), min(DISPLAY[1], y + h + 2)
        return dialog, _bounds([left, top, right - left, bottom - top])
    except (OSError, subprocess.TimeoutExpired):
        return None, None


def _entry(state):
    if not isinstance(state, dict):
        return None
    name = state.get("plugin_name")
    version = state.get("installed_version", "")
    enabled = state.get("enabled")
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        return None
    return {
        "plugin_name": name.strip()[:90],
        "installed_version": version
        if isinstance(version, str) and re.fullmatch(r"[\w.+-]{1,32}", version)
        else "",
        "enabled": enabled if isinstance(enabled, bool) else None,
        "installed_from": "cloud" if state.get("installed_from") == "cloud" else "local",
    }


def _children(folder, limit=256):
    try:
        if not stat.S_ISDIR(folder.lstat().st_mode):
            return
        with os.scandir(folder) as entries:
            yield from islice(entries, limit)
    except OSError:
        return


def collect(home):
    config = home / ".config" / "OrcaSlicer"
    root = config / "orca_plugins"
    result = {"plugins": [], "network_library": False}
    if any(p.is_symlink() for p in (config.parent, config)):
        return result
    result["bambu_hint"] = _bambu_hint(config)
    for f in _children(config / "plugins"):
        if re.fullmatch(r"libbambu_networking(?:_[0-9.]+)?\.so", f.name) and f.is_file(
            follow_symlinks=False
        ):
            result["network_library"] = True
            break

    # Only installation sidecars, never cloud credentials, plug-in code or logs.
    if root.is_symlink():
        return result
    roots = [root]
    roots.extend(
        Path(u.path) for u in _children(root / "_subscribed", 32) if u.is_dir(follow_symlinks=False)
    )
    for folder in roots:
        for p in _children(folder):
            if p.name.startswith((".", "__", "_subscribed", "_data")) or not p.is_dir(
                follow_symlinks=False
            ):
                continue
            info = _entry(_object(Path(p.path) / ".install_state.json"))
            if info and info not in result["plugins"]:
                result["plugins"].append(info)
                if len(result["plugins"]) == LIMIT:
                    return result
    return result


def publish(home, wire, dialog=None, bounds=None):
    data = collect(home)
    if dialog in DIALOGS.values():
        data["dialog"] = dialog
    if _bounds(bounds):
        data["bounds"] = bounds
    with tempfile.NamedTemporaryFile(dir=wire, mode="w", delete=False) as temp:
        json.dump(data, temp, ensure_ascii=False)
    os.replace(temp.name, wire / SNAPSHOT)


def inventory(wire):
    data = _object(wire / SNAPSHOT, fresh=True)
    rows = data.get("plugins")
    if not isinstance(rows, list):
        return {"available": False}
    result = {
        "available": True,
        "network_library": data.get("network_library") is True,
        "plugins": [entry for row in rows[:LIMIT] if (entry := _entry(row))],
    }
    for key, choices in (("bambu_hint", SETUP_HINTS), ("dialog", DIALOGS.values())):
        if isinstance(data.get(key), str) and data[key] in choices:
            result[key] = data[key]
    if bounds := _bounds(data.get("bounds")):
        result["bounds"] = bounds
    return result


if __name__ == "__main__":
    wire = Path(os.environ.get("FORGE_WIRE", "/wire"))
    previous = None
    last = -5
    while True:
        try:
            current = _active_window()
            if current != previous or time.monotonic() - last >= 5:
                publish(Path.home(), wire, *current)
                previous = current
                last = time.monotonic()
        except OSError:
            pass  # Status is optional. Keep the desktop usable during startup or updates.
        time.sleep(1)
