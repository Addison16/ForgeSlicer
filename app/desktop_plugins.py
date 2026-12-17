"""Small read-only inventory of Orca 2.5 install records. Also runs isolated in studio."""

import json
import os
import re
import stat
import tempfile
import time
from itertools import islice
from pathlib import Path

SNAPSHOT = "desktop-plugins.json"
LIMIT = 64


def _object(path, fresh=False):
    # Treat both the desktop volume and the wire as untrusted. Never block on a pipe.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                return {}
            if fresh and not -5 <= time.time() - info.st_mtime <= 30:
                return {}
            obj = json.loads(os.read(fd, 65537).decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        finally:
            os.close(fd)
    except (OSError, ValueError, RecursionError):
        return {}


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
    for f in _children(config / "plugins"):
        if re.fullmatch(r"libbambu_networking(?:_[0-9.]+)?\.so", f.name) and f.is_file(
            follow_symlinks=False
        ):
            result["network_library"] = True
            break

    # Only installation sidecars, never cloud credentials, plug-in files, settings or logs.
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


def publish(home, wire):
    with tempfile.NamedTemporaryFile(dir=wire, mode="w", delete=False) as temp:
        json.dump(collect(home), temp, ensure_ascii=False)
    os.replace(temp.name, wire / SNAPSHOT)


def inventory(wire):
    data = _object(wire / SNAPSHOT, fresh=True)
    rows = data.get("plugins")
    if not isinstance(rows, list):
        return {"available": False}
    return {
        "available": True,
        "network_library": data.get("network_library") is True,
        "plugins": [entry for row in rows[:LIMIT] if (entry := _entry(row))],
    }


if __name__ == "__main__":
    while True:
        try:
            publish(Path.home(), Path("/wire"))
        except OSError:
            pass  # Status is optional. Keep the desktop usable during startup or updates.
        time.sleep(5)
