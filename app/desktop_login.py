#!/usr/bin/python3 -I
"""Offer a single Orca-initiated Bambu browser login to the controlling phone.

Also runs as the desktop's HTTPS handler. No shell, persistent file, browser
profile or new network listener. Only Orca can redeem the short-lived ticket.
"""

import asyncio
import contextlib
import http.client
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

SOCKET = "bambu-login.sock"
TTL = 300
TICKET = re.compile(r"[A-Za-z0-9._~+/=-]{8,2048}")
BAMBU = {
    sub + "bambulab." + suffix
    for sub in ("", "www.", "account.", "passport.")
    for suffix in ("com", "cn")
}


def browser_url(url):
    """Validate on both sides of /wire. Never offer arbitrary desktop links."""
    if not isinstance(url, str) or len(url) > 8192 or not re.fullmatch(r"[!-~]+", url) or "\\" in url:
        return False
    try:
        link = urlsplit(url)
        if link.scheme != "https" or link.fragment or not link.query:
            return False
        query = parse_qs(link.query, max_num_fields=50)
        if any(key.lower() in ("access_token", "refresh_token", "ticket", "password") for key in query):
            return False
        if link.netloc in BAMBU:
            if not re.fullmatch(r"/(?:[a-zA-Z-]{2,10}/)?(?:sign-in|login|oauth/authorize)/?", link.path):
                return False
            # Permit Bambu's own sign-in callback and Orca's loopback URL.
            # A client on the desktop must not supply a third-party return site.
            for key in ("to", "redirect_url", "redirect_uri", "returnUrl", "next"):
                if key not in query:
                    continue
                (target,) = query[key]
                if not _destination(target, nested=True):
                    return False
            return True
        if link.netloc == "accounts.google.com" and link.path in ("/o/oauth2/auth", "/o/oauth2/v2/auth"):
            (target,) = query["redirect_uri"]
            callback = urlsplit(target)
            return (
                callback.scheme == "https"
                and callback.netloc in BAMBU
                and _destination(target, nested=True)
            )
    except (KeyError, ValueError):
        pass
    return False


def _destination(target, nested):
    if not re.fullmatch(r"[!-~]+", target) or "\\" in target or target.startswith("//"):
        return False
    if re.fullmatch(r"http://(?:localhost|127\.0\.0\.1):\d{1,5}(?:/[^?#]*)?", target):
        return True
    parsed = urlsplit(target)
    if not nested or not (
        target.startswith("/") or (parsed.scheme == "https" and parsed.netloc in BAMBU)
    ):
        return False
    query = parse_qs(parsed.query, max_num_fields=50)
    for key in ("redirect_url", "redirect_uri", "to", "next", "returnUrl"):
        if key in query:
            (value,) = query[key]
            if not _destination(value, nested=False):
                return False
    return True


def orca_port(pid, url):
    """Pin the callback to an actual listener owned by the packaged Orca process."""
    process = Path("/proc") / str(int(pid))
    if os.readlink(process / "exe") != "/opt/orca/bin/orca-slicer":
        return None
    owned = set()
    for entry in (process / "fd").iterdir():
        with contextlib.suppress(FileNotFoundError):
            owned.add(os.readlink(entry))
    ports = set()
    for line in (process / "net/tcp").read_text().splitlines()[1:]:
        row = line.split()
        host, port = row[1].split(":")
        if (
            row[3] == "0A"
            and host in ("00000000", "0100007F")
            and f"socket:[{row[9]}]" in owned
            and int(port, 16) >= 1024
        ):
            ports.add(int(port, 16))
    # The callback is often nested in the encoded 'to' parameter. Google can
    # instead carry it in opaque state. Never guess between multiple listeners.
    for _ in range(3):
        url = unquote(url)
    hints = re.findall(r"http://(?:localhost|127\.0\.0\.1):(\d{1,5})\b", url)
    if hints:
        ports &= set(map(int, hints))
    return next(iter(ports)) if len(ports) == 1 else None


def deliver(port, ticket):
    """Construct a fixed local request. Do not forward a pasted URL or follow Location."""
    if not isinstance(ticket, str) or not TICKET.fullmatch(ticket):
        return False
    query = urlencode({"ticket": ticket, "redirect_url": "https://bambulab.com"})
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=18)) as connection:
        connection.request("GET", "/?" + query)
        with connection.getresponse() as response:
            return (
                response.status == 302
                and response.getheader("Location") == "https://bambulab.com?result=success"
            )


class Login:
    def __init__(self, url, pid, port):
        self.url, self.pid, self.port = url, pid, port
        self.attempt = secrets.token_urlsafe(24)
        self.owner = None
        self.expires = time.monotonic() + TTL
        self.done = asyncio.Event()

    async def handle(self, message):
        owner = message.get("owner")
        if (
            self.done.is_set()
            or time.monotonic() >= self.expires
            or not owner
            or self.owner not in (None, owner)
        ):
            return {}
        if message.get("action") == "open":
            self.owner = owner
            return {"url": self.url, "port": self.port, "attempt": self.attempt}
        if owner != self.owner or message.get("attempt") != self.attempt:
            return {}
        if message.get("action") == "cancel":
            self.done.set()
            return {"cancelled": True}
        if message.get("action") != "finish":
            return {}
        # Consume before any I/O. A delayed response must never trigger a replay.
        self.done.set()
        if orca_port(self.pid, self.url) != self.port:
            return {}
        return {"accepted": deliver(self.port, message.get("ticket"))}

    async def client(self, reader, writer):
        try:
            data = json.loads(await asyncio.wait_for(reader.readline(), 2))
            if isinstance(data, dict):
                result = await self.handle(data)
                writer.write(json.dumps(result).encode() + b"\n")
                await writer.drain()
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            pass
        finally:
            writer.close()

    async def serve(self, wire):
        path = wire / SOCKET
        temp = wire / (SOCKET + "-" + self.attempt[:8])
        async with await asyncio.start_unix_server(self.client, temp, limit=4096):
            inode = temp.stat().st_ino
            os.replace(temp, path)
            try:
                await asyncio.wait_for(self.done.wait(), TTL)
            finally:
                with contextlib.suppress(OSError):
                    if path.lstat().st_ino == inode:
                        path.unlink()


async def request(wire, message):
    """Web side. The desktop volume can be read-only and is never trusted."""
    async with asyncio.timeout(22 if message["action"] == "finish" else 2):
        reader, writer = await asyncio.open_unix_connection(wire / SOCKET, limit=16384)
        try:
            writer.write(json.dumps(message).encode() + b"\n")
            await writer.drain()
            data = json.loads(await reader.readline())
            return data if isinstance(data, dict) else {}
        finally:
            writer.close()


if __name__ == "__main__" and len(sys.argv) == 2 and browser_url(sys.argv[1]):
    os.umask(0o077)
    try:
        pid = os.environ["FORGE_ORCA_PID"]
        url = sys.argv[1]
        port = orca_port(pid, url)
        if port:
            asyncio.run(Login(url, pid, port).serve(Path(os.environ.get("FORGE_WIRE", "/wire"))))
    except (OSError, ValueError, KeyError):
        pass  # Never include a sign-in address or ticket in diagnostics.
