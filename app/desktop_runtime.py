"""One on-demand Orca process group for a standalone ForgeSlice image."""

import asyncio
import contextlib
import logging
import os
import signal
import stat
import tempfile
from pathlib import Path

from . import store

LAUNCHER = Path("/opt/desktop.sh")
SHARED_WIRE = Path("/wire")
START_TIMEOUT = 145
_process = None
_monitor = None
_failure = False
_local_wire = None


def wire():
    return _local_wire or SHARED_WIRE


def external():
    # Older Compose installations already mount /wire read-only. A stopped
    # companion must never silently switch to a different account or profile.
    if os.getenv("FORGESLICE_DESKTOP") == "external" or SHARED_WIRE.is_mount():
        return True
    try:
        if os.statvfs(SHARED_WIRE).f_flag & os.ST_RDONLY and not os.statvfs("/").f_flag & os.ST_RDONLY:
            return True
        return any(row.split()[4] == "/wire" for row in Path("/proc/self/mountinfo").read_text().splitlines())
    except OSError:
        return False


def protected():
    from landlock import LandlockError, landlock_abi_version

    try:
        return landlock_abi_version() >= 3
    except (LandlockError, OSError):
        return False


def mode():
    if os.getenv("FORGESLICE_DESKTOP") == "off":
        return "disabled"
    if not LAUNCHER.is_file():
        return "unavailable"
    if external():
        return "external"
    if os.geteuid() == 0:
        return "unavailable"
    return "builtin" if protected() else "shared"


def state():
    if _monitor and not _monitor.done():
        return "starting"
    if _failure:
        return "shared_failed" if mode() == "shared" else "failed"
    return mode()


async def _stop_group(proc):
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), 4)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    await proc.wait()


async def _watch(proc, temp, ready):
    global _failure, _local_wire, _process
    try:
        async with asyncio.timeout(START_TIMEOUT):
            while proc.returncode is None and not ready():
                await asyncio.sleep(0.5)
            if proc.returncode is not None:
                _failure = True
                return
        _failure = bool(await proc.wait())
    except TimeoutError:
        _failure = True
    finally:
        if _failure:
            logging.warning("Orca desktop stopped (exit %s)", proc.returncode if proc.returncode is not None else "timeout")
        await _stop_group(proc)
        _process = _local_wire = None
        temp.cleanup()


async def start(ready, *, allow_shared=False):
    """Called under the API's startup lock. No client-supplied program, arguments or paths."""
    global _process, _local_wire, _monitor, _failure
    if _process is not None or ready():
        return
    kind = mode()
    if kind not in ("builtin", "shared") or (kind == "shared" and not allow_shared):
        return
    _failure = False
    home = store.DATA / "desktop"
    temp = None
    try:
        home.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(home.lstat().st_mode):
            raise OSError("Invalid desktop profile")
        temp = tempfile.TemporaryDirectory(prefix="orca-wire-", dir="/tmp")
        env = {
            "PATH": "/opt/venv/bin:/usr/bin:/bin",
            "HOME": str(home),
            "LANG": "C.UTF-8",
            "FORGE_WIRE": temp.name,
        }
        # Run the guard in a fresh interpreter, never in the web worker.
        command = ["/usr/bin/dbus-run-session", "--", "/bin/bash", str(LAUNCHER)]
        if kind == "builtin":
            command = ["/opt/venv/bin/python", "-I", str(store.ROOT / "app/desktop_guard.py")]
        _process = await asyncio.create_subprocess_exec(
            *command, env=env, cwd="/", start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        if temp:
            temp.cleanup()
        _failure = True
        return
    _local_wire = Path(temp.name)
    _monitor = asyncio.create_task(_watch(_process, temp, ready))
    await asyncio.sleep(0)  # Enter the monitor's cleanup block before shutdown can cancel it.


async def shutdown():
    global _monitor, _failure
    if _monitor:
        _monitor.cancel()
        await asyncio.gather(_monitor, return_exceptions=True)
        _monitor = None
    _failure = False
