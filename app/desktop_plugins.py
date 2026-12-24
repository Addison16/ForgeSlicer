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
DIALOGS = {"Login": "login", "Preferences": "preferences"}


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
    if isinstance(providers, str):
        if "bbl" not in providers.split(";"):
            return "cloud"
        if app.get("installed_networking") in (False, "false", "0"):
            return "network"
        return "home"
    return None


def _dialog():
    # No screen scraping or input automation. Match only the two standard Orca dialogs.
    try:
        result = subprocess.run(
            [
                "xdotool", "search", "--onlyvisible", "--limit", "1", "--name",
                "^(Login|Preferences)$", "getwindowname",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=1,
        )
        if result.returncode:
            return None
        return DIALOGS.get(result.stdout.strip().decode("utf-8", "replace"))
    except (OSError, subprocess.TimeoutExpired):
        return None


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


def publish(home, wire, dialog=None):
    data = collect(home)
    if dialog in DIALOGS.values():
        data["dialog"] = dialog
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
    return result


if __name__ == "__main__":
    wire = Path(os.environ.get("FORGE_WIRE", "/wire"))
    previous = None
    last = -5
    while True:
        try:
            current = _dialog()
            if current != previous or time.monotonic() - last >= 5:
                publish(Path.home(), wire, current)
                previous = current
                last = time.monotonic()
        except OSError:
            pass  # Status is optional. Keep the desktop usable during startup or updates.
        time.sleep(1)
