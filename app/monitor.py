"""Optional read-only print watcher. No printer commands or automatic retries."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import time
from dataclasses import dataclass

import httpx
from fastapi import APIRouter
from fastapi.responses import Response

from . import bambu, store
from .printer import Printer

router = APIRouter()
_INTERVAL = 10
_FRAME_ROUTE = "/_monitor/"
_frames: dict[str, tuple[float, bytes]] = {}
_WEBHOOK = re.compile(r"https://discord\.com/api(?:/v10)?/webhooks/[0-9]{5,24}/[A-Za-z0-9_.-]{16,256}")
_NETWORKS = tuple(
    ipaddress.ip_network(block)
    for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "::1/128", "fc00::/7")
)
_LABELS = {
    "printing": "Print started",
    "paused": "Print paused",
    "complete": "Print complete",
    "cancelled": "Print cancelled",
    "error": "Printer error",
    "shutdown": "Printer shutdown",
    "alert": "Possible print failure. Check the live camera and printer.",
}


class _PrivateLogs(logging.Filter):
    """Suppress capability URLs in common HTTP logs, even if access logs are enabled."""

    def filter(self, record):
        text = record.getMessage()
        return not any(
            marker in text for marker in (_FRAME_ROUTE, "%2F_monitor%2F", "/webhooks/", "Bearer ")
        )


@dataclass(frozen=True, repr=False)
class _Services:
    discord: str
    ml: str
    frames: str
    token: str
    issues: tuple[str, ...]


def _local(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return any(addr in network for network in _NETWORKS)
    except ValueError:
        return False


def _base(value: str) -> str:
    """Allow a private host or Docker service label. No proxy, path or credentials."""
    try:
        url = httpx.URL(value)
        label = re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,62}", url.host)
        if (
            url.scheme == "http"
            and not url.userinfo
            and not url.fragment
            and not url.query
            and url.path == "/"
            and url.port
            and 0 < url.port < 65536
            and (label or _local(url.host))
        ):
            return str(url).rstrip("/")
    except (httpx.InvalidURL, ValueError):
        pass
    return ""


async def _private_address(value: str) -> str:
    # Pin container names to private IPs for both outbound inference and the
    # callback. Public DNS results and link-local metadata services are refused.
    url = httpx.URL(value)
    if _local(url.host):
        return value
    addresses = await asyncio.get_running_loop().getaddrinfo(url.host, url.port, type=socket.SOCK_STREAM)
    ips = [item[4][0] for item in addresses]
    if not ips or not all(_local(ip) for ip in ips):
        raise ValueError("Expected a private address")
    return str(url.copy_with(host=sorted(ips, key=lambda ip: ":" in ip)[0]))


def _services() -> _Services:
    webhook, ml, frames, token = (
        os.getenv(name, "").strip()
        for name in ("DISCORD_WEBHOOK_URL", "OBICO_ML_URL", "OBICO_FRAME_BASE", "OBICO_ML_TOKEN")
    )
    issues = []
    if webhook and not _WEBHOOK.fullmatch(webhook):
        webhook = ""
        issues.append("Check DISCORD_WEBHOOK_URL. Use the HTTPS webhook copied from discord.com.")
    if ml or frames:
        ml, frames = _base(ml), _base(frames)
        if not ml or not frames or not re.fullmatch(r"[!-~]{0,512}", token):
            ml = frames = ""
            issues.append(
                "Check OBICO_ML_URL, OBICO_FRAME_BASE and the optional token. Use local HTTP origins with ports."
            )
    return _Services(webhook, ml, frames, token, tuple(issues))


def settings() -> dict:
    config = _services()
    return {"discord": bool(config.discord), "obico": bool(config.ml), "issues": list(config.issues)}


@dataclass
class _Watch:
    revision: str = ""
    stage: str = ""
    filename: str = ""
    score: float | None = None
    checked_at: float | None = None
    last_sample: float | None = None
    high_since: float | None = None
    streak: int = 0
    alert: bool = False
    warned: bool = False
    message: str = ""
    delivery_error: str = ""

    def clear(self):
        self.score = self.checked_at = self.last_sample = self.high_since = None
        self.streak = 0
        self.alert = self.warned = False
        self.message = ""

    def sample(self, value: float) -> bool:
        now = time.monotonic()
        if self.last_sample is None or now - self.last_sample > 2.5 * _INTERVAL:
            self.score, self.high_since, self.streak = 0.0, None, 0
        # Obico's documented simple smoother, span 12, ten-second sampling.
        self.score += (2 / 13) * (value - self.score)
        self.checked_at, self.last_sample = time.time(), now
        if self.score > 0.8:
            if self.high_since is None:
                self.high_since = now
            self.streak += 1
            if self.streak >= 7 and now - self.high_since >= 60:
                self.alert = True
        else:
            self.high_since, self.streak = None, 0
            if self.score < 0.38:
                self.alert = False
        self.message = (
            "Possible print failure. Check the camera and printer."
            if self.alert
            else "Camera monitoring active."
        )
        if self.alert and not self.warned:
            self.warned = True
            return True
        return False


_watches: dict[str, _Watch] = {}


def latest(printer_id: str) -> dict:
    watch = _watches.get(printer_id) or _Watch()
    return {
        "alert": watch.alert,
        "message": watch.message,
        "score": round(watch.score, 3) if watch.score is not None else None,
        "checked_at": watch.checked_at,
        "delivery_error": watch.delivery_error,
    }


@router.get(_FRAME_ROUTE + "{ticket}", include_in_schema=False)
async def consume_frame(ticket: str):
    """The private ML worker gets one GET per prediction, scoped to one JPEG."""
    entry = _frames.pop(ticket, None)
    headers = {"Cache-Control": "no-store, private", "X-Content-Type-Options": "nosniff"}
    if entry is None or entry[0] <= time.monotonic():
        return Response(status_code=404, headers=headers)
    return Response(entry[1], media_type="image/jpeg", headers=headers)


async def _notify(config: _Services, printer_name: str, event: str, watch: _Watch, transport=None):
    if not config.discord:
        return
    # Only the user-defined printer label and an event are shared. Strip
    # Markdown, URLs and mention syntax in addition to disabling all mentions.
    label = re.sub(r"[^\w -]", " ", printer_name, flags=re.UNICODE).replace("_", " ")
    label = " ".join(label.split())[:60] or "Printer"
    payload = {
        "content": f"**ForgeSlice** · {label} · {_LABELS[event]}",
        "allowed_mentions": {"parse": []},
        "flags": 4,
    }
    try:
        async with (
            asyncio.timeout(7),
            httpx.AsyncClient(trust_env=False, follow_redirects=False, transport=transport) as client,
        ):
            async with client.stream(
                "POST", config.discord, params={"wait": "true"}, json=payload
            ) as response:
                if not response.is_success:
                    raise ValueError("Delivery failed")
    except (httpx.HTTPError, TimeoutError, ValueError, OSError):
        # A lost response can mean a successful send. Never re-send blindly.
        watch.delivery_error = "Discord delivery unconfirmed. Check the channel and webhook."
    else:
        watch.delivery_error = ""


def _score(data: bytes) -> float:
    result = json.loads(data)
    boxes = result.get("detections") if isinstance(result, dict) else None
    if not isinstance(boxes, list) or len(boxes) > 4096:
        raise ValueError("Invalid detector response")
    total = 0.0
    for box in boxes:
        if (
            not isinstance(box, list)
            or len(box) != 3
            or box[0] != "failure"
            or type(box[1]) not in (int, float)
            or not 0 <= box[1] <= 1
            or not isinstance(box[2], list)
            or len(box[2]) != 4
        ):
            raise ValueError("Invalid detection")
        total += box[1]
    return total


async def _predict(config: _Services, printer: Printer, transport=None) -> float:
    async with asyncio.timeout(18):
        ml, frames = await asyncio.gather(_private_address(config.ml), _private_address(config.frames))
        snapshot = await printer.camera(snapshot=True)
        if snapshot.media_type != "image/jpeg" or not snapshot.body.startswith(b"\xff\xd8"):
            raise ValueError("No JPEG snapshot")
        ticket = secrets.token_urlsafe(32)
        headers = {"X-Deadline": str(int(time.time()) + 10)}
        if config.token:
            headers["Authorization"] = "Bearer " + config.token
        _frames[ticket] = (time.monotonic() + 12, snapshot.body)
        try:
            async with httpx.AsyncClient(
                timeout=11, trust_env=False, follow_redirects=False, transport=transport
            ) as client:
                async with client.stream(
                    "GET", ml + "/p/", headers=headers, params={"img": frames + _FRAME_ROUTE + ticket}
                ) as response:
                    if response.status_code != 200 or ticket in _frames:
                        raise ValueError("Detector did not verify this frame")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > 512 * 1024:
                            raise ValueError("Response too large")
                    return _score(data)
        finally:
            _frames.pop(ticket, None)


async def _poll(config: _Services, row: dict, watch: _Watch, *, transport=None):
    printer = bambu.client(row, Printer)
    status = await printer.status()
    state, filename = status["state"], status["filename"]
    if state in ("offline", "busy", "startup"):
        if state == "offline":
            watch.message = "Monitoring unavailable while printer is offline."
        return
    if not config.ml:
        watch.message = ""
    new_job = state == "printing" and (
        watch.stage not in ("printing", "paused") or watch.filename != filename
    )
    event = None
    # Take a baseline on startup and edits. Avoid re-announcing a previous
    # result or an already running job after a server restart.
    if watch.stage:
        if new_job:
            event = "printing"
        elif state in ("error", "shutdown") and watch.stage not in ("error", "shutdown"):
            event = state
        elif (
            state != watch.stage
            and state in ("paused", "complete", "cancelled")
            and (watch.stage in ("printing", "paused") or (filename and filename != watch.filename))
        ):
            event = state
    if new_job or state not in ("printing", "paused"):
        watch.clear()
    watch.stage, watch.filename = state, filename
    if event:
        await _notify(config, row["name"], event, watch, transport)
    if config.ml and state == "paused" and not watch.alert:
        watch.message = "Camera checks paused with print."
    if config.ml and state == "printing":
        try:
            value = await _predict(config, printer, transport)
        except (ValueError, httpx.HTTPError, OSError, TimeoutError, RecursionError):
            watch.streak, watch.high_since = 0, None
            watch.message = "Camera check unavailable. Check the feed and local Obico connection."
            return
        if watch.sample(value):
            await _notify(config, row["name"], "alert", watch, transport)


async def run():
    """Start only enabled monitors. One task per printer, no overlapping polls."""
    config = _services()
    if not (config.discord or config.ml):
        return
    guard = _PrivateLogs()
    logs = [
        logging.getLogger(name)
        for name in ("httpx", "httpcore.http11", "httpcore.http2", "uvicorn.access")
    ]
    for log in logs:
        log.addFilter(guard)
    tasks = {}
    slots = asyncio.Semaphore(4)

    async def once(row, watch):
        try:
            async with slots:
                await _poll(config, row, watch)
        except Exception:
            # Never log external errors containing webhook URLs or camera data.
            watch.message = "Monitoring check failed. Verify the local printer settings."

    try:
        while True:
            try:
                rows = {p["id"]: p for p in await asyncio.to_thread(store.records, "printers")}
            except Exception:
                await asyncio.sleep(_INTERVAL)
                continue
            for key in list(_watches):
                if key not in rows or rows[key].get("revision") != _watches[key].revision:
                    task = tasks.pop(key, None)
                    if task:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                    _watches.pop(key, None)
            for key, row in rows.items():
                if key not in tasks or tasks[key].done():
                    watch = _watches.setdefault(key, _Watch(row.get("revision")))
                    tasks[key] = asyncio.create_task(once(row, watch))
            await asyncio.sleep(_INTERVAL)
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        _frames.clear()
        _watches.clear()
        for log in logs:
            log.removeFilter(guard)
