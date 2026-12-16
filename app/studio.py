"""Isolated desktop transport and user-directed file exchange. Never import plugin code."""

import asyncio
import contextlib
import hashlib
import os
import re
import shutil
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect

from . import nexprint, plugins, store

WIRE = Path("/wire")
EXCHANGE = Path("/exchange")
sessions = set()


def ready():
    # Abrupt container stops may leave a socket inode in the shared volume.
    try:
        sock = WIRE / "orca.sock"
        return (
            not sock.is_symlink()
            and sock.is_socket()
            and time.time() - (WIRE / "ready").stat(follow_symlinks=False).st_mtime < 45
        )
    except OSError:
        return False


def require_ready():
    if not ready():
        raise ValueError("Orca desktop is not ready. Check its status in Settings.")


def check_origin(ws):
    try:
        origin = urlsplit(ws.headers.get("origin", ""))
        return (
            origin.scheme in ("https", "http")
            and origin.netloc
            and origin.netloc.lower() == ws.headers.get("host", "").lower()
            and (origin.scheme == "https") == (ws.url.scheme == "wss")
        )
    except ValueError:
        return False


async def connect(ws: WebSocket, session, maintenance):
    def permitted():
        saved = store.get("sessions", session)
        return saved and saved["expires"] > time.time() and not maintenance()

    if not check_origin(ws) or not permitted() or not ready() or sessions:
        await ws.close(1008)
        return
    sessions.add(ws)
    writer = None
    tasks = []
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(WIRE / "orca.sock"), 5)
        await ws.accept(subprotocol="binary" if "binary" in ws.scope["subprotocols"] else None)

        async def inbound():
            while True:
                data = await ws.receive_bytes()
                if not data or len(data) > 1024 * 1024:
                    return
                writer.write(data)
                await writer.drain()

        async def outbound():
            while data := await reader.read(65536):
                await ws.send_bytes(data)

        async def expire():
            while permitted():
                store.put("updates", dict(id="desktop", until=time.time() + 15))
                await asyncio.sleep(4)

        tasks = [asyncio.create_task(fn()) for fn in (inbound, outbound, expire)]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, WebSocketDisconnect):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if writer:
            writer.close()
        with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
            await ws.close()
        sessions.discard(ws)
        store.remove("updates", "desktop")


def export_file(source, filename, plugin=False, expected=None):
    require_ready()
    if plugin:
        if not expected or plugins.inspect(source, filename)["sha256"] != expected:
            raise ValueError("The plug-in changed. Review the file again.")
    else:
        if source.suffix not in (".stl", ".3mf"):
            raise ValueError("Choose an STL or 3MF model.")
        filename = re.sub(r"[^a-zA-Z0-9_-]+", "-", Path(filename).stem)[:72].strip("-") or "model"
        filename += source.suffix
    if expected and not plugin:
        with source.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                raise ValueError("Project changed. Export a new copy.")
    # Flat shared volume. Never follow symlinks, replace a file or execute an upload.
    try:
        with (EXCHANGE / filename).open("xb") as dest, source.open("rb") as src:
            shutil.copyfileobj(src, dest)
    except FileExistsError:
        if expected and not plugin:
            try:
                with os.fdopen(
                    os.open(EXCHANGE / filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
                ) as f:
                    st = os.fstat(f.fileno())
                    if (
                        stat.S_ISREG(st.st_mode)
                        and st.st_nlink == 1
                        and st.st_size == source.stat().st_size
                        and hashlib.file_digest(f, "sha256").hexdigest() == expected
                    ):
                        return {"name": filename}
            except OSError:
                pass
        raise ValueError(
            "Already in /exchange. Rename or remove that file in Orca before copying again."
        ) from None
    except OSError:
        raise ValueError("Could not copy to the desktop. Check available storage.") from None
    return {"name": filename}


def files(key="", target=None):
    require_ready()
    return nexprint.inbox(key, target, folder=EXCHANGE, extensions=nexprint.MODELS)


def inventory():
    require_ready()
    return nexprint.inbox(folder=EXCHANGE, extensions=(*nexprint.MODELS, ".py", ".whl"))


def discard(key):
    entry = next((item for item in inventory() if item["id"] == key), None)
    if not entry:
        raise ValueError("File changed or removed. Refresh the exchange.")
    path = EXCHANGE / entry["name"]
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or nexprint._key(path.name, st) != key:
            raise ValueError("File changed. Refresh the exchange.")
        path.unlink()
    except OSError:
        raise ValueError("Cannot remove this exchange copy.") from None
    return {"ok": True}
