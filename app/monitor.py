"""Server-side print watcher. Only an explicit per-printer policy can request a pause."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, replace

import httpx
from fastapi import APIRouter
from fastapi.responses import Response

from . import bambu, chatgpt, store, vision
from .printer import Printer
from .vision import _base, _private_address

router = APIRouter()
_INTERVAL = 10
_FRAME_ROUTE = "/_monitor/"
_frames: dict[str, tuple[float, bytes]] = {}
_WEBHOOK = re.compile(r"https://discord\.com/api(?:/v10)?/webhooks/[0-9]{5,24}/[A-Za-z0-9_.-]{16,256}")
_LABELS = {
    "printing": "Print started",
    "paused": "Print paused",
    "complete": "Print complete",
    "cancelled": "Print cancelled",
    "error": "Printer error",
    "shutdown": "Printer shutdown",
    "alert": "Possible print failure. Check the live camera and printer.",
    "test": "Test alert from AI print monitoring.",
    "unavailable": "Camera checks unavailable. Open Live and inspect the printer.",
}


class _PrivateLogs(logging.Filter):
    """Suppress capability URLs in common HTTP logs, even if access logs are enabled."""

    def filter(self, record):
        text = record.getMessage()
        return not any(
            marker in text
            for marker in (
                _FRAME_ROUTE,
                "%2F_monitor%2F",
                "/webhooks/",
                "Bearer ",
                "/auth/callback",
                "code_verifier",
            )
        )


@dataclass(frozen=True, repr=False)
class _Services:
    discord: str
    ml: str
    frames: str
    token: str
    issues: tuple[str, ...]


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

    version: str = ""
    previous: dict | None = None
    candidate: str = ""
    digest: bytes = b""
    next_check: float = 0
    incident: str = ""
    blocked: str = ""
    unavailable: bool = False

    def interrupt(self):
        self.candidate, self.high_since, self.streak = "", None, 0

    def clear(self):
        self.score = self.checked_at = self.last_sample = self.high_since = None
        self.interrupt()
        self.next_check, self.digest, self.incident = 0, b"", ""
        self.unavailable = False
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
        "incident": watch.incident,
        "unavailable": watch.unavailable or bool(watch.blocked),
        "message": watch.blocked or watch.message,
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
    detail = watch.incident if event == "alert" and watch.incident else _LABELS[event]
    payload = {
        "content": f"**ForgeSlice** · {label} · {detail}",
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


async def _predict(config: _Services, printer: Printer, transport=None, *, watch=None) -> float:
    async with asyncio.timeout(18):
        ml, frames = await asyncio.gather(_private_address(config.ml), _private_address(config.frames))
        snapshot = await printer.camera(snapshot=True)
        if snapshot.media_type != "image/jpeg" or not snapshot.body.startswith(b"\xff\xd8"):
            raise ValueError("No JPEG snapshot")
        if watch is not None:
            digest = hashlib.sha256(snapshot.body).digest()
            if watch.digest == digest:
                raise ValueError("Repeated frame")
            watch.digest = digest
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


def options(row, config):
    if "vision" in row:
        return vision.Options.model_validate(row["vision"])
    return vision.Options(source="obico", mode="warn") if config.ml else vision.Options()


def keep_settings(old, row):
    if "vision" in old:
        # A new camera or printer must never inherit consent to share images or pause.
        if all(
            old.get(k) == row.get(k) for k in ("machine", "url", "serial", "camera_url", "snapshot_url")
        ):
            row.update(vision=old["vision"], vision_version=old["vision_version"])
            if old.get("vision_secret"):
                row["vision_secret"] = old["vision_secret"]
        else:
            row.update(vision=vision.Options().model_dump(), vision_version=secrets.token_hex(8))


def _current(row):
    actual = store.get("printers", row["id"])
    if not actual or any(actual.get(k) != row.get(k) for k in ("revision", "vision_version")):
        return False
    if row.get("vision", {}).get("source") == "chatgpt":
        chatgpt.require(row["vision"]["account"])
    return True


def _changed(before, now):
    if before is None:
        return False
    return before["filename"] != now["filename"] or any(
        before.get(k) is not None and now.get(k) is not None and now[k] < before[k]
        for k in ("progress", "elapsed", "layer")
    )


async def _pause(printer, row, before, started):
    if before.get("controls") is False:
        return "Controls locked. Pause manually."
    if not before.get("filename"):
        return "Print unidentified. Pause manually."

    def guard(current):
        return (
            current["state"] == "printing"
            and current.get("controls", True)
            and not _changed(before, current)
            and time.monotonic() - started <= 60
            and _current(row)
        )

    try:
        async with asyncio.timeout(22):
            await printer.control("pause", pause_guard=guard)
            after = await printer.status()
            if after["state"] == "paused" and before["filename"] == after["filename"]:
                return "Print paused. Inspect before resuming."
    except Exception:
        # A timeout may follow a successful command. Never send a second one.
        pass
    return "Pause unconfirmed. Check the printer now."


def failure_hook():
    config = _services()
    if config.discord:
        return config.discord
    row = store.get("monitor", "discord")
    return chatgpt.unseal(row["secret"]) if row else ""


async def discord_channel(action, webhook):
    config = _services()
    if config.discord and (action != "test" or webhook):
        raise ValueError("The server manages this Discord channel.")
    if action == "clear":
        store.remove("monitor", "discord")
        return {"saved": False}
    hook = webhook or failure_hook()
    if not hook or not _WEBHOOK.fullmatch(hook):
        raise ValueError("Use the complete HTTPS webhook from discord.com.")
    if action == "test":
        watch = _Watch()
        await _notify(replace(config, discord=hook), "Camera", "test", watch)
        if watch.delivery_error:
            raise ValueError(watch.delivery_error)
        return {"sent": True}
    store.put("monitor", {"id": "discord", "secret": chatgpt.seal(hook)})
    return {"saved": True}


async def _warning(config, row, event, watch, transport):
    if not config.discord:
        try:
            config = replace(config, discord=failure_hook())
        except Exception:
            watch.delivery_error = "Check your saved Discord webhook."
            return
    await _notify(config, row["name"], event, watch, transport)


async def _check(config, row, watch, settings, printer, status, transport):
    now = time.monotonic()
    obico = settings.source == "obico"
    if watch.blocked or now < watch.next_check:
        return
    if not obico:
        watch.next_check = now + settings.interval
    try:
        if obico:
            if not config.ml:
                raise vision.Problem("Check the Obico settings on the server.")
            value = await _predict(
                config, printer, transport, watch=watch if settings.mode == "pause" else None
            )
            confirmed = watch.sample(value)
            description = "Possible print failure"
        else:
            if not _current(row):
                return
            finding, confidence, digest = await vision.check(
                vision.with_key(settings, row),
                printer,
                transport,
                current=lambda: _current(row),
                previous=watch.digest,
            )
            if not _current(row):
                return
            if digest == watch.digest:
                raise vision.Problem("Camera image repeated. Check that the feed is live.")
            watch.digest = digest
            watch.checked_at = time.time()
            description = vision.description(settings, finding, confidence)
            suspect = finding not in ("clear", "uncertain") and confidence >= settings.threshold
            confirmed = (
                suspect
                and watch.candidate == finding
                and watch.last_sample is not None
                and now - watch.last_sample <= settings.interval + 65
                and not watch.warned
            )
            watch.candidate = finding if suspect else ""
            watch.last_sample = now
            watch.message = description
            if suspect and not confirmed and not watch.warned:
                watch.message += " · Checking again before acting."
            if confirmed:
                watch.alert = watch.warned = True
            elif finding == "clear":
                watch.alert = False
        watch.unavailable = False
    except Exception as exc:
        watch.interrupt()
        watch.message = (
            str(exc)
            if isinstance(exc, vision.Problem)
            else ("Camera check unavailable. Check the feed and detector.")
        )
        watch.blocked = str(exc) if isinstance(exc, vision.Blocked) else ""
        if not watch.unavailable and "vision" in row:
            watch.unavailable = True
            await _warning(config, row, "unavailable", watch, transport)
        return
    if not confirmed:
        return
    if "vision" in row and not _current(row):
        return
    action = "Check the printer now."
    if settings.mode == "pause":
        action = await _pause(printer, row, status, now)
    watch.incident = description + ". " + action
    watch.message = watch.incident
    await _warning(config, row, "alert", watch, transport)


async def _poll(config: _Services, row: dict, watch: _Watch, *, transport=None):
    settings = options(row, config)
    printer = bambu.client(row, Printer)
    status = await printer.status()
    state, filename = status["state"], status["filename"]
    if state in ("offline", "busy", "startup"):
        watch.interrupt()
        watch.message = "Monitoring unavailable until the printer reports its state."
        return
    new_job = state == "printing" and (
        watch.stage not in ("printing", "paused")
        or watch.filename != filename
        or _changed(watch.previous, status)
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
    if state == "printing" and watch.stage == "paused" and watch.incident:
        watch.incident = (
            "Print resumed. Inspect the previous warning. Automatic pause will not repeat for this job."
        )
        watch.message = watch.incident
    watch.stage, watch.filename, watch.previous = state, filename, status
    if event and config.discord and not (state == "paused" and watch.incident):
        await _notify(config, row["name"], event, watch, transport)
    if settings.mode == "off":
        watch.message = ""
    elif state == "paused":
        watch.interrupt()
        watch.message = watch.incident or "Camera checks paused with print."
    elif state == "printing":
        await _check(config, row, watch, settings, printer, status, transport)


async def test_frame(row, settings):
    config = _services()
    checked = vision.with_key(vision.validate(settings, config.ml), row)
    printer = bambu.client(row, Printer)
    if checked.source == "obico":
        try:
            score = await _predict(config, printer)
        except Exception:
            raise vision.Problem("Check the printer camera and Obico connection.") from None
        return {"result": f"Obico score {score:.2f}"}
    finding, confidence, _ = await vision.check(checked, printer)
    return {"result": vision.description(checked, finding, confidence)}


def alerts():
    return [
        {
            "id": key,
            "message": (watch.incident if watch.alert else "") or watch.blocked or watch.message,
            "error": watch.delivery_error,
        }
        for key, watch in _watches.items()
        if watch.alert or watch.unavailable or watch.blocked
    ]


async def run(changes=None):
    """Start only enabled monitors. One task per printer, no overlapping polls."""
    config = _services()
    if changes is None and not (config.discord or config.ml):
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
            watch.interrupt()
            watch.message = "Monitoring check failed. Verify the local printer settings."

    try:
        while True:
            try:
                if changes:
                    changes.clear()
                rows = {
                    p["id"]: p
                    for p in await asyncio.to_thread(store.records, "printers")
                    if config.discord or options(p, config).mode != "off"
                }
            except Exception:
                await asyncio.sleep(_INTERVAL)
                continue
            for key in list(_watches):
                if (
                    key not in rows
                    or rows[key].get("revision") != _watches[key].revision
                    or rows[key].get("vision_version", "") != _watches[key].version
                ):
                    task = tasks.pop(key, None)
                    if task:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                    _watches.pop(key, None)
            for key, row in rows.items():
                if key not in tasks or tasks[key].done():
                    watch = _watches.setdefault(
                        key, _Watch(row.get("revision"), version=row.get("vision_version", ""))
                    )
                    tasks[key] = asyncio.create_task(once(row, watch))
            if changes is None:
                await asyncio.sleep(_INTERVAL)
            else:
                try:
                    await asyncio.wait_for(changes.wait(), _INTERVAL if rows else None)
                except TimeoutError:
                    pass
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        _frames.clear()
        _watches.clear()
        for log in logs:
            log.removeFilter(guard)
