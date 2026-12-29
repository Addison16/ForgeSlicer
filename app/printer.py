"""Narrow, authenticated Moonraker client and same-origin JPEG camera relay.

Connection settings come from the operator. Model sources, jobs and uploaded
files cannot supply URLs, Moonraker API paths or arbitrary printer commands.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import re
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import urljoin
from weakref import WeakValueDictionary

import anyio
import httpx
from fastapi.responses import Response, StreamingResponse

from . import buglog


class PrinterError(ValueError):
    """Safe error for the authenticated UI. Never include upstream bodies or URLs."""

    def __init__(self, message, *, reason="", status=None):
        super().__init__(message)
        self.reason = reason
        self.http_status = status


class StartBlocked(PrinterError):
    """The file or readiness check failed before any start command was sent."""


class _Interrupted(PrinterError):
    """A lost response. Only read-only operations may be repeated."""


# These are the objects used by SimpleAF on the K1 family. Moonraker omits
# objects absent from other Klipper configurations.
_OBJECTS = {
    "webhooks": ["state"],
    "print_stats": None,
    "display_status": ["message"],
    "virtual_sdcard": ["progress", "is_active"],
    "pause_resume": ["is_paused"],
    "idle_timeout": ["state"],
    "extruder": ["temperature", "target"],
    "heater_bed": ["temperature", "target"],
    "temperature_sensor chamber_temp": ["temperature"],
    "temperature_sensor chamber": ["temperature"],
    "temperature_fan chamber_fan": ["temperature"],
    "gcode_move": ["speed_factor"],
    "fan": ["speed"],
    "output_pin light_pin": ["value"],
}

_MAX_FRAME = 8 * 1024 * 1024
_MAX_GCODE = 1024 * 1024 * 1024
_MEDIA_HEADERS = {
    "Cache-Control": "no-store, private",
    "X-Accel-Buffering": "no",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
}
_locks: WeakValueDictionary = WeakValueDictionary()


def _url(raw: str, camera: bool = False) -> httpx.URL:
    error = "Use an absolute HTTP(S) URL without credentials."
    if not isinstance(raw, str) or len(raw) > 2048 or re.search(r"[\s\x00-\x1f\x7f\\#]", raw):
        raise PrinterError(error)
    try:
        url = httpx.URL(raw)
    except (ValueError, httpx.InvalidURL):
        raise PrinterError(error) from None
    if (
        url.scheme not in ("http", "https")
        or not url.host
        or url.userinfo
        or (url.port is not None and not 0 < url.port <= 65535)
        or (not camera and "?" in raw)
    ):
        raise PrinterError(error)
    if camera and any(
        re.search(r"pass|user|token|auth|secret|key|signature|credential", key, re.I)
        for key in url.params
    ):
        raise PrinterError("Do not include credentials in a camera URL.")
    try:
        addr = ip_address(url.host)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", url.host):
            raise PrinterError(error) from None
    else:
        if addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            raise PrinterError(error)
    return url


def validate_config(config: dict) -> dict:
    """Validate trusted administrator settings. Private LAN addresses are expected."""
    config = dict(config)
    config["url"] = str(_url(config.get("url", ""))).rstrip("/")
    for name in ("camera_url", "snapshot_url"):
        if config.get(name):
            config[name] = str(_url(config[name], camera=True))
    key = config.get("api_key") or ""
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{0,512}", key):
        raise PrinterError("Invalid Moonraker API key format.")
    return config


def _filename(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,154}\.gcode", value):
        raise PrinterError("Invalid remote G-code filename.")
    return value


def _check_response(response: httpx.Response, device: str = "Moonraker"):
    if response.is_success:
        return
    if response.status_code in (401, 403):
        if device == "Camera":
            raise PrinterError("Camera access denied. Check camera permissions.")
        raise PrinterError(
            "Moonraker access denied. Check your API key and trusted clients.",
            reason="HTTP",
            status=response.status_code,
        )
    if response.is_redirect:
        raise PrinterError(f"{device} redirected the request. Configure the final address.")
    if device == "Moonraker" and response.status_code in (408, 502, 503, 504):
        raise _Interrupted(
            f"Moonraker or its proxy returned HTTP {response.status_code}.",
            reason="HTTP",
            status=response.status_code,
        )
    if response.status_code == 413 and device == "Moonraker":
        raise PrinterError(
            "The file exceeds the upload limit on Moonraker or its proxy (HTTP 413).",
            reason="HTTP",
            status=413,
        )
    raise PrinterError(
        f"{device} returned HTTP {response.status_code}. Check the device and its logs.",
        reason="HTTP",
        status=response.status_code,
    )


def _number(value, default=None):
    if type(value) in (float, int) and -1e10 < value < 1e10:
        return value
    return default


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _bounds(response, offset, block):
    """Validate contiguous single ranges. Return exclusive end and whole-file length."""
    headers = response.headers
    length = headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,10}", length) or not 0 < int(length) <= _MAX_GCODE:
            raise PrinterError("Invalid G-code length.", reason="Invalid length")
        length = int(length)
    if headers.get("content-encoding", "identity").lower() != "identity":
        raise PrinterError("Unexpected encoding for G-code.", reason="Invalid range")
    if response.status_code == 200 and "content-range" not in headers:
        return length, length
    match = re.fullmatch(
        r"bytes ([0-9]{1,10})-([0-9]{1,10})/([0-9]{1,10})", headers.get("content-range", ""), re.I
    )
    if response.status_code == 206 and match:
        first, last, total = map(int, match.groups())
        if (
            first == offset < total <= _MAX_GCODE
            and last + 1 == min(offset + block, total)
            and length in (None, last + 1 - first)
        ):
            return last + 1, total
    raise PrinterError("Invalid byte range from Moonraker or its proxy.", reason="Invalid range")


def _interrupted(exc, device="Moonraker", command=False):
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        message = f"Could not connect to {device}. Check the address, port and network."
    elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        message = f"The request to {device} timed out."
    else:
        message = f"The connection to {device} was interrupted."
    if command:
        message += " Check the printer before trying again."
    return _Interrupted(message, reason=type(exc).__name__)


@asynccontextmanager
async def _network(seconds: int, device="Moonraker", command=False):
    try:
        async with asyncio.timeout(seconds):
            yield
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError) as exc:
        raise _interrupted(exc, device, command) from None


def _discovered_url(base: str, raw: str) -> str | None:
    """Only follow a device-supplied webcam URL on that same device, never another host."""
    if not isinstance(raw, str) or not raw or raw.startswith("//"):
        return None
    origin = _url(base)
    # The SimpleAF nginx webcam proxy listens on 80. Moonraker itself
    # listens on 7125 and does not handle relative /webcam routes.
    if origin.port == 7125:
        origin = origin.copy_with(port=None)
    try:
        url = _url(urljoin(str(origin) + "/", raw), camera=True)
    except (PrinterError, ValueError):
        return None
    if url.host != origin.host or (origin.scheme == "https" and url.scheme != "https"):
        return None
    if not re.fullmatch(
        r"/(?:webcam\d*|camera\d*|cam\d*|stream|snapshot|video|mjpeg|jpg)?/?"
        r"(?:stream|snapshot|video|mjpeg|jpg)?(?:\.(?:jpe?g|mjpeg|mjpg))?",
        url.path,
        re.I,
    ):
        return None
    return str(url)


class _CameraResponse(StreamingResponse):
    """Release the camera even when the browser leaves in the middle of send()."""

    def __init__(self, parts, frames):
        self.frames = frames
        super().__init__(
            parts, headers=_MEDIA_HEADERS, media_type="multipart/x-mixed-replace; boundary=forgeframe"
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.frames.aclose()


async def _decode_frames(response: httpx.Response) -> AsyncIterator[bytes]:
    _check_response(response, "Camera")
    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime not in ("multipart/x-mixed-replace", "image/jpeg", "image/jpg"):
        raise PrinterError("Expected an MJPEG stream or a JPEG snapshot.")
    # Reframe only JPEG data, discarding upstream headers, non-image parts and
    # multipart boundaries. Bound both frame size and wait for slow senders.
    buf = bytearray()
    offset = 0
    deadline = asyncio.get_running_loop().time() + 12
    async for chunk in response.aiter_bytes():
        if asyncio.get_running_loop().time() > deadline:
            raise PrinterError("Camera frame timed out.")
        buf.extend(chunk)
        while True:
            end = buf.find(b"\xff\xd9", offset)
            if end < 0:
                if len(buf) > _MAX_FRAME:
                    raise PrinterError("Camera frame is too large.")
                offset = max(0, len(buf) - 1)
                break
            start = buf.find(b"\xff\xd8", 0, end)
            if start < 0 or end + 2 > _MAX_FRAME:
                raise PrinterError("Invalid camera frame.")
            frame = bytes(buf[start : end + 2])
            del buf[: end + 2]
            offset = 0
            yield frame
            if mime != "multipart/x-mixed-replace":
                return
            deadline = asyncio.get_running_loop().time() + 12
    raise PrinterError("Camera stream ended. Reconnect to try again.")


class _UploadReader(io.BufferedReader):
    """Count only G-code bytes handed to HTTPX, excluding multipart overhead."""

    def __init__(self, path, metrics):
        super().__init__(path.open("rb", buffering=0))
        self.metrics = metrics

    def read(self, size=-1):
        # HTTPX requests the next chunk after writing the last one. The final
        # read at EOF means all bytes were sent, not that Moonraker accepted them.
        self.metrics["bytes"] = self.tell()
        return super().read(size)


class Printer:
    def __init__(self, config: dict, *, transport=None, trace=None):
        self.config = validate_config(config)
        self.url = self.config["url"]
        self.transport = transport
        self.trace = trace or buglog.Transfer(self.url, enabled=False)

    def _client(self, *, camera=False, transfer=False) -> httpx.AsyncClient:
        # A fresh camera client prevents sharing cookies or a Moonraker API key
        # with a stream server, including a camera hosted on the same hostname.
        headers = {"Accept-Encoding": "identity"}
        if not camera and self.config.get("api_key"):
            headers["X-Api-Key"] = self.config["api_key"]
        transport = self.transport
        if transfer and transport is None:
            # Don't reuse a socket closed by a printer after a long file transfer.
            # HTTPX retries only failed connection establishment, never a sent POST.
            transport = httpx.AsyncHTTPTransport(
                trust_env=False, retries=1, limits=httpx.Limits(max_keepalive_connections=0)
            )
        return httpx.AsyncClient(
            headers=headers,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(8, connect=4),
        )

    @asynccontextmanager
    async def _exclusive(self):
        # Do not let delayed button presses wait in line, especially print starts.
        # Saved web and direct connections to the same K1 share the action lock.
        key = self.url
        if key.startswith("http://") and key.endswith(":7125") and httpx.URL(key).path == "/":
            key = key.removesuffix(":7125")
        lock = _locks.setdefault((asyncio.get_running_loop(), key), asyncio.Lock())
        if lock.locked():
            raise PrinterError("A printer action is already in progress.")
        async with lock:
            yield

    async def _request(self, client, endpoint, *, post=False, command=False, seconds=10, **kwargs):
        async with _network(seconds, command=command):
            async with client.stream(
                "POST" if post else "GET", self.url + endpoint, **kwargs
            ) as response:
                _check_response(response)
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2 * 1024 * 1024:
                        raise PrinterError("Moonraker response exceeds the size limit.")
        if command and not raw.strip():
            raise _Interrupted(
                "Moonraker returned an empty reply. Check the printer before trying again.",
                reason="Lost reply",
            )
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise PrinterError("Invalid Moonraker response. Check the printer API address.") from None
        if not isinstance(body, dict) or "error" in body:
            raise PrinterError("Moonraker rejected the request. Check the printer logs.")
        # File upload returns its object directly. RPC endpoints wrap theirs.
        return body.get("result", body)

    async def _optional(self, client, endpoint):
        try:
            return _mapping(await self._request(client, endpoint))
        except PrinterError:
            return {}

    async def _cameras(self, client) -> tuple[str | None, str | None]:
        stream, snapshot = self.config.get("camera_url"), self.config.get("snapshot_url")
        if stream or snapshot:
            return stream or None, snapshot or None
        data = await self._optional(client, "/server/webcams/list")
        cams = data.get("webcams")
        for cam in cams if isinstance(cams, list) else []:
            if not isinstance(cam, dict) or cam.get("enabled", True) is not True:
                continue
            if str(cam.get("service", "")).lower() in ("", "mjpegstreamer", "mjpeg", "ustreamer"):
                stream = _discovered_url(self.url, cam.get("stream_url"))
            snapshot = _discovered_url(self.url, cam.get("snapshot_url"))
            if stream or snapshot:
                return stream, snapshot
        return None, None

    def _base_status(self) -> dict:
        return {
            **{key: self.config.get(key) for key in ("id", "name", "machine")},
            "online": False,
            "ready": False,
            "state": "offline",
            "message": "",
            "display": "",
            "filename": "",
            "progress": 0.0,
            "elapsed": 0,
            "eta": None,
            "layer": None,
            "layers": None,
            "nozzle": None,
            "nozzle_target": None,
            "bed": None,
            "bed_target": None,
            "chamber": None,
            "speed": 100,
            "fan": 0,
            "light": None,
            "queue": 0,
            "camera": False,
            "snapshot": False,
        }

    async def _status(self, client, *, cameras=False, for_print=False) -> dict:
        out = self._base_status()
        calls = [
            self._request(client, "/printer/objects/query", post=True, json={"objects": _OBJECTS}),
            self._request(client, "/server/job_queue/status"),
        ]
        if cameras:
            calls.append(self._cameras(client))
        data, queue, *feeds = await asyncio.gather(*calls, return_exceptions=True)
        if cameras and isinstance(feeds[0], tuple):
            out["camera"] = out["snapshot"] = any(feeds[0])
        if isinstance(data, PrinterError):
            if for_print and isinstance(data, _Interrupted):
                self.trace.log("Retry", error=data)
                await asyncio.sleep(0.4)
                return await self._status(client)
            self.trace.metrics["status"] = data.http_status
            out["message"] = str(data)
            return out
        objects = _mapping(_mapping(data).get("status"))
        if not objects:
            out["message"] = "Printer status unavailable. Check the Klipper connection."
            return out

        def obj(name):
            return _mapping(objects.get(name))

        stats, sd = obj("print_stats"), obj("virtual_sdcard")
        out["display"] = self._console_text(obj("display_status").get("message"), 240)
        hook = obj("webhooks").get("state")
        state = stats.get("state")
        allowed = ("printing", "paused", "standby", "complete", "cancelled", "error")
        if hook != "ready":
            state = hook if hook in ("startup", "shutdown", "error") else "offline"
            out["message"] = "Klipper is unavailable. Check the printer console."
        elif state not in allowed:
            state = "busy"
            out["message"] = "Print state unknown."
        elif state == "error":
            out["message"] = "Print error. Check the printer console."
        elif state in ("printing", "paused") and obj("pause_resume").get("is_paused") is True:
            state = "paused"
        elif state in ("standby", "complete", "cancelled") and (
            sd.get("is_active") is not False
            or obj("pause_resume").get("is_paused") is True
            or obj("idle_timeout").get("state") == "Printing"
        ):
            state = "busy"
            out["message"] = "Printer is still active. Wait for it to become idle."

        idle = state in ("standby", "complete", "cancelled")
        if for_print and idle and isinstance(queue, _Interrupted):
            # Refresh both reads so an old idle state cannot authorize a start.
            self.trace.log("Retry", error=queue)
            await asyncio.sleep(0.4)
            return await self._status(client)
        if isinstance(queue, PrinterError):
            self.trace.metrics["status"] = queue.http_status
        queue_error = str(queue) if isinstance(queue, PrinterError) else ""
        queue = _mapping(queue)
        waiting = queue.get("queued_jobs")
        queue_known = isinstance(waiting, list) and queue.get("queue_state") in ("paused", "ready")
        out["queue"] = len(waiting) if isinstance(waiting, list) else 0
        if idle and not queue_known:
            state = "busy"
            out["message"] = "Print queue is busy or unavailable."
            if queue_error:
                out["message"] = f"Print queue unavailable. {queue_error}"
        elif idle and waiting:
            state = "busy"
            out["message"] = "Clear the Moonraker queue before starting another job."

        elapsed = max(0, int(_number(stats.get("total_duration"), 0)))
        printing = max(0, _number(stats.get("print_duration"), elapsed))
        progress = max(0, min(1, _number(sd.get("progress"), 0)))
        if state == "complete":
            progress = 1
        elif state in ("printing", "paused") and progress >= 0.005 and printing:
            out["eta"] = round(printing * (1 - progress) / progress)
        info = _mapping(stats.get("info"))
        name = stats.get("filename")
        light = _number(obj("output_pin light_pin").get("value"))
        out.update(
            online=state != "offline",
            state=state,
            ready=state in ("standby", "complete", "cancelled"),
            filename=name[:256] if isinstance(name, str) else "",
            progress=progress,
            elapsed=elapsed,
            layer=_number(info.get("current_layer")),
            layers=_number(info.get("total_layer")),
            speed=round(_number(obj("gcode_move").get("speed_factor"), 1) * 100),
            fan=round(_number(obj("fan").get("speed"), 0) * 100),
            light=None if light is None else light > 0,
        )
        for key, sensor in (("nozzle", "extruder"), ("bed", "heater_bed")):
            out[key] = _number(obj(sensor).get("temperature"))
            out[key + "_target"] = _number(obj(sensor).get("target"))
        for sensor in (
            "temperature_sensor chamber_temp",
            "temperature_sensor chamber",
            "temperature_fan chamber_fan",
        ):
            out["chamber"] = _number(obj(sensor).get("temperature"))
            if out["chamber"] is not None:
                break
        return out

    async def status(self, *, for_print=False) -> dict:
        async with self._client() as client:
            return await self._status(client, cameras=not for_print, for_print=for_print)

    def _console_text(self, text, limit):
        if not isinstance(text, str):
            return ""
        key = self.config.get("api_key")
        if key:
            text = text.replace(key, "[hidden]")
        text = re.sub(
            r"(?i)\b(api[_-]?key|access[_-]?token|password|authorization|token)(\s*[:=]\s*)(?:bearer\s+)?[^\s&]+",
            r"\1\2[hidden]",
            text,
        )
        text = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[hidden]@", text)
        text = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)
        text = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
        return text[:limit] + ("…" if len(text) > limit else "")

    async def console(self) -> list[dict]:
        """Read only Moonraker's bounded command and response history."""
        async with self._client() as client:
            result = await self._request(client, "/server/gcode_store", params={"count": 100}, seconds=5)
        rows = _mapping(result).get("gcode_store")
        if not isinstance(rows, list):
            raise PrinterError("This printer did not return a Moonraker console.")
        entries = []
        for row in rows[-100:]:
            item = _mapping(row)
            stamp = _number(item.get("time"))
            text = item.get("message")
            if stamp is None or stamp < 0 or not isinstance(text, str):
                continue
            text = self._console_text(text, 1024)
            if not text:
                continue
            kind = "command" if item.get("type") == "command" else "response"
            if kind == "response" and re.search(
                r"(?im)^[ \t]*(?://[ \t]*)?(?:!!|(?:error|warning|shutdown|failed)\b)", text
            ):
                kind = "alert"
            entries.append(dict(time=stamp, kind=kind, message=text))
        return entries

    async def upload(self, path: Path, filename: str) -> dict:
        """Upload a local slice using a new unique name, never enqueue or start."""
        filename = _filename(filename)
        async with self._exclusive(), self._client(transfer=True) as client:
            try:
                size = path.stat().st_size
                self.trace.metrics["total"] = size
                if not 0 < size <= _MAX_GCODE:
                    raise PrinterError("G-code file is empty or larger than 1 GiB.")
                checksum = await asyncio.to_thread(_digest, path)
                with _UploadReader(path, self.trace.metrics) as handle:
                    result = await self._request(
                        client,
                        "/server/files/upload",
                        post=True,
                        seconds=600,
                        timeout=httpx.Timeout(180, connect=5),
                        data={"root": "gcodes", "print": "false", "checksum": checksum},
                        files={"file": (filename, handle, "application/octet-stream")},
                    )
            except OSError:
                raise PrinterError("Unable to read the local G-code file.") from None
            result = _mapping(result)
            item = _mapping(result.get("item"))
            if result.get("print_started") is True or result.get("print_queued") is True:
                raise PrinterError("Unexpected print or queue activity. Check the printer immediately.")
            if (
                result.get("print_started") is not False
                or result.get("print_queued") is not False
                or item.get("root") != "gcodes"
                or item.get("path") != filename
                or item.get("size") != size
            ):
                raise PrinterError(
                    "Could not verify the upload. Check the file and Moonraker preprocessing."
                )
            return {"filename": filename, "size": size, "checksum": checksum}

    async def verify_file(self, path: Path, filename: str):
        """Check an acknowledged upload without sending any command or modifying the printer."""
        filename = _filename(filename)
        async with self._exclusive():
            try:
                checksum = await asyncio.to_thread(_digest, path)
            except OSError:
                raise PrinterError("Unable to read the local G-code file.") from None
            await self._verify(filename, checksum, "File check")

    async def _verify(self, filename: str, checksum: str, stage="Verification"):
        # Reuse a socket only for these read-only requests. The final status and
        # start use a separate client. The deadline covers all blocks and retries.
        try:
            with self.trace.step(stage):
                async with _network(600), self._client() as client:
                    await self._verify_blocks(client, filename, checksum)
        except PrinterError as exc:
            raise StartBlocked(f"G-code verification failed. {exc}") from None

    async def _verify_blocks(self, client, filename, checksum):
        digest = hashlib.sha256()
        offset = failures = retries = 0
        total = validator = None
        block = 1024 * 1024
        while True:
            # Commit only a complete response. A broken stream cannot add bytes
            # twice or leave an unchecked gap in the digest.
            info = self.trace.metrics = dict(
                offset=offset, bytes=offset, total=total, block=block, attempt=failures + 1
            )
            try:
                async with client.stream(
                    "GET",
                    self.url + "/server/files/gcodes/" + filename,
                    timeout=httpx.Timeout(45, connect=5),
                    headers={
                        "Cache-Control": "no-cache",
                        "Range": f"bytes={offset}-{offset + block - 1}",
                    },
                ) as response:
                    info["status"] = response.status_code
                    _check_response(response)
                    full = response.status_code == 200
                    end, size = _bounds(response, offset, block)
                    tag = response.headers.get("etag") or response.headers.get("last-modified")
                    if offset and (size != total or validator != tag):
                        raise PrinterError(
                            "The printer file changed during verification.", reason="File changed"
                        )
                    info["total"] = size
                    # A server ignoring Range may serve the entire file. Never
                    # append that full response to an already verified prefix.
                    candidate = hashlib.sha256() if full else digest.copy()
                    count = 0 if full else offset
                    async for chunk in response.aiter_bytes():
                        count += len(chunk)
                        info["bytes"] = count
                        if count > _MAX_GCODE or (end is not None and count > end):
                            raise PrinterError("Unexpected G-code length.", reason="Invalid length")
                        candidate.update(chunk)
                    if end is not None and count != end:
                        raise _Interrupted("The G-code download ended early.", reason="Short read")
            except (httpx.HTTPError, OSError) as exc:
                error = _interrupted(exc)
            except _Interrupted as exc:
                error = exc
            else:
                self.trace.notice = ""
                digest, offset, total, validator = candidate, count, size, tag
                failures = 0
                if full or offset == total:
                    break
                continue
            failures += 1
            retries += 1
            if retries > 8 or failures >= (3 if info["bytes"] > offset else 2):
                raise error
            self.trace.log("Retry", error=error)
            block = max(16 * 1024, block // 8)
            await asyncio.sleep(0.4)

        if not offset or not hmac.compare_digest(digest.hexdigest(), checksum):
            raise PrinterError(
                "G-code on printer differs from the reviewed slice. Print blocked.",
                reason="Checksum mismatch",
            )

    async def _command(self, client, endpoint, **kwargs):
        result = await self._request(
            client,
            endpoint,
            post=True,
            command=True,
            seconds=45,
            timeout=httpx.Timeout(40, connect=4),
            **kwargs,
        )
        if result != "ok":
            raise _Interrupted(
                "Command not confirmed. Check the printer before trying again.", reason="Lost reply"
            )

    async def start(self, filename: str, checksum: str) -> dict:
        filename = _filename(filename)
        if not isinstance(checksum, str) or not re.fullmatch("[a-f0-9]{64}", checksum):
            raise PrinterError("Missing or invalid slice checksum.")
        async with self._exclusive(), self._client(transfer=True) as client:
            await self._verify(filename, checksum)
            with self.trace.step("Readiness"):
                state = await self._status(client, for_print=True)
                if not state["ready"]:
                    reason = state["message"] or "Printer is not idle."
                    raise StartBlocked(f"Final printer check failed. {reason}", reason="Not ready")
            with self.trace.step("Start"):
                try:
                    await self._command(client, "/printer/print/start", json={"filename": filename})
                except _Interrupted as exc:
                    self.trace.log("Checking", error=exc)
                    # The command may already be running. Never submit it twice.
                    for delay in (0, 1):
                        await asyncio.sleep(delay)
                        current = await self._status(client)
                        if current["filename"] == filename and current["state"] in (
                            "printing",
                            "paused",
                        ):
                            break
                    else:
                        raise
            return {"filename": filename, "started": True}

    async def control(self, action: str, params: dict | None = None, *, pause_guard=None) -> dict:
        params = {} if params is None else params
        if not isinstance(params, dict) or action not in (
            "pause",
            "resume",
            "cancel",
            "emergency_stop",
            "light",
            "speed",
        ):
            raise PrinterError("Unknown printer action.")
        async with self._client() as client:
            # Emergency stop must not wait on a status request or an upload.
            if action == "emergency_stop":
                await self._command(client, "/printer/emergency_stop")
                return {"ok": True}
            if action == "light" and type(params.get("on")) is not bool:
                raise PrinterError("Select light on or off.")
            if action == "speed":
                percent = params.get("percent")
                if type(percent) is not int or not 10 <= percent <= 150:
                    raise PrinterError("Choose an integer speed between 10% and 150%.")
            async with self._exclusive():
                state = await self._status(client)
                if not state["online"]:
                    raise PrinterError(state["message"] or "Printer offline.")
                if pause_guard is not None and (action != "pause" or not pause_guard(state)):
                    raise PrinterError("Print or monitor changed. Pause skipped.")
                if action == "light":
                    if state["light"] is None:
                        raise PrinterError("This printer does not expose a light pin.")
                    script = f"SET_PIN PIN=light_pin VALUE={int(params['on'])}"
                    await self._command(client, "/printer/gcode/script", json={"script": script})
                else:
                    allowed = {
                        "pause": ("printing",),
                        "resume": ("paused",),
                        "speed": ("printing", "paused"),
                        "cancel": ("printing", "paused"),
                    }
                    if state["state"] not in allowed[action]:
                        raise PrinterError("This control is unavailable in the current printer state.")
                    if action == "speed":
                        await self._command(
                            client, "/printer/gcode/script", json={"script": f"M220 S{percent}"}
                        )
                    else:
                        await self._command(client, "/printer/print/" + action)
                return {"ok": True}

    async def _frames(self, stream, still) -> AsyncIterator[bytes]:
        async with self._client(camera=True) as client:
            while True:
                try:
                    async with client.stream("GET", stream or still) as response:
                        async for frame in _decode_frames(response):
                            yield frame
                except (httpx.HTTPError, OSError, PrinterError) as exc:
                    if stream and still and stream != still:
                        stream = None  # fall back to one snapshot per second
                        continue
                    if isinstance(exc, PrinterError):
                        raise
                    raise PrinterError("Camera unavailable. Check the stream URL.") from None
                await asyncio.sleep(1)

    async def camera(self, snapshot: bool = False) -> Response:
        async with self._client() as client:
            stream, still = await self._cameras(client)
        if not stream and not still:
            raise PrinterError("No compatible camera found. Configure an MJPEG URL or JPEG snapshot.")
        frames = self._frames(None if snapshot and still else stream, still)
        try:
            async with _network(16, device="Camera"):
                first = await anext(frames)
        except BaseException:
            await frames.aclose()
            raise
        if snapshot:
            await frames.aclose()
            return Response(first, media_type="image/jpeg", headers=_MEDIA_HEADERS)

        async def parts():
            try:
                frame = first
                while True:
                    yield (
                        b"--forgeframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(frame)).encode()
                        + b"\r\n\r\n"
                        + frame
                        + b"\r\n"
                    )
                    frame = await anext(frames)
            except (PrinterError, StopAsyncIteration):
                yield b"--forgeframe--\r\n"
            finally:
                with anyio.CancelScope(shield=True):
                    await frames.aclose()

        return _CameraResponse(parts(), frames)
