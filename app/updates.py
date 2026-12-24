"""Orca release checks and a narrow, opt-in handoff to an Unraid host timer.

The app never receives Docker access. Only the host runs the image builder.
"""

import asyncio
import functools
import re
import subprocess
import sys
import tempfile
import time

import httpx

from . import bambu, orca, store, studio
from .printer import Printer

API = "https://api.github.com/repos/OrcaSlicer/OrcaSlicer/releases/latest"
VERSION = r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}"
DAY = 86400
LEASE = 720


def number(v):
    return tuple(map(int, v.split("."))) if v and re.fullmatch(VERSION, v) else ()


@functools.lru_cache
def installed():
    binary = orca.binary()
    stamp = binary.parent / "forge.lock"
    if stamp.is_file():
        value = stamp.read_text().split()[0]
        return value if number(value) else ""
    if not orca.available():
        return ""
    try:
        with tempfile.TemporaryDirectory() as directory:
            info = subprocess.run(
                [binary, "--help"], capture_output=True, timeout=12, check=True, cwd=directory
            )
        match = re.search(rb"OrcaSlicer-([0-9.]+):", info.stdout)
        return match[1].decode() if match else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def release(data):
    if (
        not isinstance(data, dict)
        or data.get("prerelease") is not False
        or data.get("draft") is not False
    ):
        raise ValueError("No stable release metadata.")
    if not isinstance(data.get("assets"), list):
        raise ValueError("Missing release assets.")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch("v" + VERSION, tag):
        raise ValueError("New release format. Review it before updating.")
    version = tag[1:]
    name = f"OrcaSlicer_Linux_AppImage_Ubuntu2404_V{version}.AppImage"
    url = f"https://github.com/OrcaSlicer/OrcaSlicer/releases/download/{tag}/{name}"
    assets = [
        a
        for a in data["assets"]
        if isinstance(a, dict)
        and a.get("name") == name
        and a.get("browser_download_url") == url
        and a.get("state") == "uploaded"
    ]
    digest = assets[0].get("digest") if len(assets) == 1 else None
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError(
            "No matching x86-64 Linux package with a verified digest. Keeping the current build."
        )
    return version, digest[7:]


def fetch():
    try:
        response = httpx.get(
            API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "ForgeSlice-update-check"},
            timeout=15,
            follow_redirects=False,
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError, ImportError):
        raise ValueError(
            "Could not check GitHub. The current build is unchanged. Try again later."
        ) from None
    return release(data)


def get(key):
    return store.get("updates", key) or {}


def save(key, **values):
    store.put("updates", dict(id=key, at=time.time(), **values))


def locked():
    return get("lease").get("until", 0) > time.time()


def status():
    now = time.time()
    check = get("check")
    current = installed()
    latest = check.get("version", "")
    preferences = get("preferences")
    helper = get("helper")
    work = get("work")
    return dict(
        installed=current,
        latest=latest,
        checked=check.get("at"),
        error=check.get("error"),
        newer=bool(current and number(latest) > number(current)),
        previous=helper.get("previous", ""),
        helper=now - helper.get("at", 0) < 1200,
        auto=preferences.get("auto", False),
        daily=preferences.get("daily", False),
        locked=locked(),
        requested=get("request").get("action", ""),
        phase=work.get("phase", ""),
        message=work.get("message", ""),
        studio=studio.ready(),
    )


def check():
    if time.time() - get("check").get("at", 0) < 60:
        return status()
    try:
        version, _ = fetch()
    except ValueError as exc:
        save("check", error=str(exc))
    else:
        save("check", version=version)
    return status()


async def daily():
    while True:
        if get("preferences").get("daily") and time.time() - get("check").get("at", 0) > DAY:
            await asyncio.to_thread(check)
        await asyncio.sleep(900)


def request(action):
    state = status()
    if locked() or (state["phase"] == "building" and time.time() - get("work")["at"] < 3600):
        raise ValueError("An update is already running.")
    if action in ("daily", "off", "auto"):
        if action == "auto" and (not state["helper"] or state["studio"]):
            raise ValueError(
                "Connect the host timer and stop the desktop before enabling automatic upgrades."
            )
        save("preferences", daily=action != "off", auto=action == "auto")
    elif action == "cancel":
        save("request")
        save("work")
    elif action in ("update", "rollback"):
        if not state["helper"]:
            raise ValueError("Install the Unraid timer first.")
        if action == "update" and (not state["newer"] or time.time() - state["checked"] > DAY):
            raise ValueError("Check for a new stable release first.")
        if action == "rollback" and not state["previous"]:
            raise ValueError("There is no saved image to restore.")
        if studio.sessions:
            raise ValueError("Close the connected desktop first.")
        if action == "rollback":
            save("preferences", daily=state["daily"], auto=False)
        save("request", action=action, version=state["latest" if action == "update" else "previous"])
        save("work", phase="waiting", message="Queued for the next host check.")
    else:
        raise ValueError("Unknown update action.")
    return status()


async def idle():
    if (
        any(j["state"] in ("queued", "slicing") for j in store.records("jobs"))
        or get("transfer").get("until", 0) > time.time()
        or get("desktop").get("until", 0) > time.time()
    ):
        return False
    try:
        async with asyncio.timeout(35):
            for config in store.records("printers"):
                if not (await bambu.client(config, Printer).status())["ready"]:
                    return False
    except Exception:
        return False
    return True


def plan(previous, desktop):
    save("helper", previous=previous if number(previous) else "")
    state = status()
    if locked():
        return
    target = get("request")
    if target.get("action"):
        if number(target["version"]):
            print(target["action"], target["version"])
    elif state["auto"] and not desktop and not state["studio"]:
        if time.time() - get("check").get("at", 0) > DAY:
            state = check()
        if state["newer"] and not (state["phase"] == "failed" and time.time() - get("work")["at"] < DAY):
            print("auto", state["latest"])


def mark(phase, previous=""):
    messages = {
        "building": "Building and testing the candidate. Your current image is still running.",
        "waiting": "Waiting for an idle printer, an empty slice queue and a closed desktop session.",
        "switching": "Restarting ForgeSlice. Reconnect in a moment.",
        "done": "Image verified. Reload the app to use the new version.",
        "failed": "Update failed. Check the host log and running image before retrying.",
        "restored": "Health check failed. The former image is back online.",
    }
    if phase in ("done", "failed", "restored"):
        save("request")
        if previous and number(previous):
            save("helper", previous=previous)
        if phase != "done":
            save("preferences", daily=get("preferences").get("daily", False), auto=False)
    if phase != "switching":
        save("lease", until=0)
    save("work", phase=phase, message=messages[phase])


def cli(args):
    op = args[0]
    if op == "latest":
        print(*fetch())
    elif op == "plan":
        plan(args[1], args[2] == "studio")
    elif op == "idle":
        if not asyncio.run(idle()):
            mark("waiting")
            return 3
    elif op == "release":
        save("lease", until=0)
        save("work", phase="idle", message="Workshop restarted. Check the host for backup results.")
    elif op == "pause-auto":
        save("preferences", daily=get("preferences").get("daily", False), auto=False)
    elif op == "reserve":
        save("lease", until=time.time() + LEASE)
        if not asyncio.run(idle()):
            mark("waiting")
            return 3
        mark("switching")
    elif op == "mark":
        mark(*args[1:])
    else:
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli(sys.argv[1:]))
    except ValueError as error:
        sys.exit(str(error))
