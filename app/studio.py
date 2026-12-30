"""Isolated desktop transport and user-directed file exchange. Never import plugin code."""

import asyncio
import contextlib
import hashlib
import hmac
import os
import re
import secrets
import shutil
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from . import desktop_login, desktop_plugins, desktop_runtime, nexprint, plugins, store

EXCHANGE = Path("/exchange")
sessions = set()
_login_key = secrets.token_bytes(32)


def ready():
    # Abrupt container stops may leave a socket inode in the shared volume.
    try:
        if os.getenv("FORGESLICE_DESKTOP") == "off":
            return False
        folder = desktop_runtime.wire()
        sock = (folder / "orca.sock").lstat()
        marker = (folder / "ready").lstat()
        if not stat.S_ISSOCK(sock.st_mode) or not stat.S_ISREG(marker.st_mode):
            return False
        if -5 <= time.time() - marker.st_mtime < 45:
            return True
        # Older images relied on a Compose health check. The inventory writer
        # also runs in those desktops, including installations without Compose.
        snapshot = (folder / "desktop-plugins.json").lstat()
        return stat.S_ISREG(snapshot.st_mode) and -5 <= time.time() - snapshot.st_mtime < 15
    except OSError:
        return False


def status():
    live = ready()
    state = "busy" if sessions else "ready" if live else desktop_runtime.state()
    return {"studio": live, "studio_state": state}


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


def _permitted(session, maintenance):
    saved = store.get("sessions", session)
    return saved and saved["expires"] > time.time() and not maintenance()


async def _open_display():
    return await asyncio.wait_for(
        asyncio.open_unix_connection(desktop_runtime.wire() / "orca.sock"), 5
    )


async def _heartbeat(session, maintenance, active=None):
    while (active is None or active()) and _permitted(session, maintenance):
        store.put("updates", dict(id="desktop", until=time.time() + 15))
        await asyncio.sleep(4)


async def connect(ws: WebSocket, session, maintenance):
    if not check_origin(ws) or not _permitted(session, maintenance) or not ready() or sessions:
        await ws.close(1008)
        return
    ws.state.forge_session = session
    sessions.add(ws)
    writer = None
    tasks = []
    try:
        reader, writer = await _open_display()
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

        tasks = [
            asyncio.create_task(inbound()),
            asyncio.create_task(outbound()),
            asyncio.create_task(_heartbeat(session, maintenance)),
        ]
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


class _Relay:
    """One noVNC stream for browsers that cannot upgrade to a WebSocket."""

    def __init__(self, session):
        self.session = session
        self.token = secrets.token_urlsafe(24)
        self.writer = self.monitor = None
        self.reading = self.writing = False
        self.seen = time.monotonic()

    def close(self):
        if self not in sessions:
            return
        sessions.remove(self)
        if self.monitor and self.monitor is not asyncio.current_task():
            self.monitor.cancel()
        if self.writer:
            self.writer.close()
        store.remove("updates", "desktop")

    async def watch(self, maintenance):
        try:
            await _heartbeat(self.session, maintenance, lambda: time.monotonic() - self.seen < 20)
        finally:
            self.close()

    async def read(self):
        if self.reading:
            raise HTTPException(409, "A desktop read is already in progress.")
        self.reading = True
        try:
            # Finish each response, even on a buffering proxy. A quiet screen is still live.
            data = await asyncio.wait_for(self.reader.read(256 * 1024), 4)
            if not data:
                raise ConnectionError
            return Response(data, media_type="application/octet-stream")
        except TimeoutError:
            return Response(status_code=204)
        finally:
            self.reading = False

    async def write(self, data):
        if not 0 < len(data) <= 65536:
            raise HTTPException(400, "Invalid desktop input.")
        if self.writing:
            raise HTTPException(409, "A desktop write is already in progress.")
        self.writing = True
        try:
            self.writer.write(data)
            await asyncio.wait_for(self.writer.drain(), 5)
            return Response(status_code=204)
        finally:
            self.writing = False


def close_relay():
    for client in list(sessions):
        if isinstance(client, _Relay):
            client.close()


def require_origin(request, *, secure=False):
    # Keep the browser's original HTTPS origin when TLS ends at a reverse proxy.
    origin = request.headers.get("origin", "").lower()
    host = request.headers.get("host", "").lower()
    site = request.headers.get("sec-fetch-site")
    direct = origin == f"{request.url.scheme}://{host}"
    proxied = site == "same-origin" and origin == f"https://{host}"
    if not host or site not in (None, "same-origin") or not (direct or proxied):
        raise HTTPException(403, "Use ForgeSlice from its own address.")
    local = request.url.hostname in ("localhost", "127.0.0.1", "::1")
    if secure and not origin.startswith("https://") and not local:
        raise HTTPException(403, "Open ForgeSlice over HTTPS for browser sign-in.")


def controls(session):
    screen = next(iter(sessions), None)
    if isinstance(screen, _Relay):
        return screen.session == session
    return isinstance(screen, WebSocket) and screen.state.forge_session == session


async def browser_login(request, session, maintenance):
    require_origin(request, secure=True)
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        body = None
    if not controls(session) or not _permitted(session, maintenance) or not ready():
        raise HTTPException(409, "Reconnect to your Orca desktop and try again.")
    # Validate explicitly so errors cannot echo ticket data or arbitrary input.
    action = body.get("action") if isinstance(body, dict) else None
    if action not in ("open", "finish", "cancel"):
        raise HTTPException(400, "Choose a sign-in action.")
    owner = hmac.digest(_login_key, session.encode(), "sha256").hex()
    message = {"owner": owner, "action": action}
    if action != "open":
        attempt = body.get("attempt")
        if not isinstance(attempt, str) or not re.fullmatch(r"[\w-]{32}", attempt):
            raise HTTPException(400, "Restart Bambu sign-in.")
        message["attempt"] = attempt
    if action == "finish":
        ticket = body.get("ticket")
        if not isinstance(ticket, str) or not desktop_login.TICKET.fullmatch(ticket):
            raise HTTPException(400, "Paste the local return address from this sign-in.")
        message["ticket"] = ticket
    wire = desktop_runtime.wire()
    status = await asyncio.to_thread(desktop_plugins.inventory, wire)
    if status.get("dialog") != "login" or not controls(session):
        raise HTTPException(409, "Open Bambu Cloud → Login in Orca first.")
    try:
        result = await desktop_login.request(wire, message)
    except (OSError, ValueError, RecursionError):
        result = {}
    if not controls(session) or not _permitted(session, maintenance):
        raise HTTPException(409, "The desktop connection ended. Check the account in Orca.")
    if action == "open":
        url, port, attempt = (result.get(key) for key in ("url", "port", "attempt"))
        if (desktop_login.browser_url(url) and type(port) is int and 1024 <= port <= 65535
                and isinstance(attempt, str) and re.fullmatch(r"[\w-]{32}", attempt)):
            return {"url": url, "port": port, "attempt": attempt}
    if action == "cancel" and result.get("cancelled") is True:
        return {"cancelled": True}
    if action == "finish" and result.get("accepted") is True:
        return {"accepted": True}
    raise HTTPException(409, "Check Bambu Cloud in Orca. If still signed out, start a new sign-in.")


async def relay(request, action, session, maintenance):
    # These POSTs also pass the API's session, Host, size and X-ForgeSlice checks.
    require_origin(request)
    if action == "open":
        if not _permitted(session, maintenance):
            raise HTTPException(423, "ForgeSlice is updating. Try again shortly.")
        if sessions:
            raise HTTPException(409, "Orca is open on another screen. Disconnect there first.")
        if not ready():
            raise HTTPException(503, "Orca is not ready. Check the desktop in Settings.")
        client = _Relay(session)
        sessions.add(client)  # Reserve the same single screen before yielding to another request.
        try:
            client.reader, client.writer = await _open_display()
            client.monitor = asyncio.create_task(client.watch(maintenance))
            return {"token": client.token}
        except OSError:
            raise HTTPException(503, "Could not reach the Orca desktop.") from None
        finally:
            if not client.monitor:
                client.close()

    # Resolve the controller after receiving the whole input. A slow upload
    # must not write to a screen that has since closed or changed owners.
    data = await request.body() if action == "write" else None
    client = next(iter(sessions), None)
    if (
        not isinstance(client, _Relay)
        or client.session != session
        or request.headers.get("x-forgeslice-desktop") != client.token
    ):
        raise HTTPException(410, "The desktop connection ended.")
    if action == "close":
        client.close()
        return Response(status_code=204)
    if not _permitted(session, maintenance):
        client.close()
        raise HTTPException(423, "ForgeSlice is updating. Try again shortly.")
    client.seen = time.monotonic()
    try:
        response = await client.read() if action == "read" else await client.write(data)
    except OSError:
        client.close()
        raise HTTPException(410, "The desktop connection ended.") from None
    if client not in sessions or not _permitted(session, maintenance):
        client.close()
        raise HTTPException(410, "The desktop connection ended.")
    return response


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
