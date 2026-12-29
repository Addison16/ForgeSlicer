"""Local connection to Bambu Lab printers. No Bambu account or cloud service is contacted.

Uses the LAN services Bambu documents at https://wiki.bambulab.com/en/general/printer-network-ports
with the access code from the printer's screen. Firmware with authorization control
shares its status with that code but only accepts most commands in Developer Mode:
https://wiki.bambulab.com/en/software/third-party-integration
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import ssl
import struct
import time
from ipaddress import IPv4Network, ip_address
from itertools import count

from . import bambu_video
from .printer import _MAX_FRAME, Printer, PrinterError, _mapping, _number, _url

MACHINE = "bambu"
MQTT_PORT = 8883
CAMERA_PORT = 6000
VIDEO_PORT = 322
IDLE = 600  # Keep one session open. P1 printers can lag if asked for a full report often.
_MAX_PACKET = 2 * 1024 * 1024
_LOCKED = 0x20000000
_CANCELLED = 0x0300400C
_BUILTIN = "bambu-camera"
# Bambu's published prefixes, then newer models identified by community projects.
# https://wiki.bambulab.com/en/general/find-sn
_MODELS = {
    "00M": "X1 Carbon",
    "00W": "X1",
    "03W": "X1E",
    "01S": "P1P",
    "01P": "P1S",
    "030": "A1 mini",
    "039": "A1",
    "094": "H2D",
    "239": "H2D Pro",
    "31B": "H2C",
    "22E": "P2S",
    "20P": "X2D",
    "26A": "A2L",
}
# These serve JPEG frames. Other models use RTSPS.
_JPEG_MODELS = ("01S", "01P", "030", "039", "26A")
_STATES = {
    "IDLE": "standby",
    "FINISH": "complete",
    "RUNNING": "printing",
    "PAUSE": "paused",
    "PREPARE": "startup",
    "SLICING": "startup",
    "INIT": "startup",
}
_DEVELOPER = (
    "Monitoring only. To use print controls here, turn on LAN Only and Developer Mode on the printer. "
    "That disconnects it from Bambu Cloud and Bambu Handy."
)


def is_bambu(config: dict) -> bool:
    return config.get("machine") == MACHINE


def client(config: dict, moonraker=Printer) -> Printer:
    return BambuPrinter(config) if is_bambu(config) else moonraker(config)


def model_name(serial: str) -> str:
    return "Bambu Lab " + _MODELS.get(serial[:3], "printer")


def address(value: str) -> str:
    value = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,253}", value):
        raise PrinterError("Enter the printer's IP address without a port or path.")
    return _url("http://" + value).host


def _serial(value) -> str:
    return value if isinstance(value, str) and re.fullmatch(r"[0-9A-Z]{12,20}", value) else ""


# --- Printer identity


def _tlv(data: bytes, at: int):
    """Read one DER element. Return its tag, content range and the next offset."""
    tag, size, start = data[at], data[at + 1], at + 2
    if size & 0x80:
        length = size & 0x7F
        if not 1 <= length <= 4:
            raise ValueError("Unsupported certificate")
        size = int.from_bytes(data[start : start + length])
        start += length
    if start + size > len(data):
        raise ValueError("Truncated certificate")
    return tag, start, start + size


def common_name(der: bytes) -> str:
    """Bambu puts the serial number in the subject common name, sometimes in an X.509 v1 leaf."""
    try:
        _, at, _ = _tlv(der, 0)
        _, at, _ = _tlv(der, at)
        if der[at] == 0xA0:  # explicit version, absent in v1
            at = _tlv(der, at)[2]
        for _ in range(4):  # serial, signature, issuer, validity
            at = _tlv(der, at)[2]
        _, at, end = _tlv(der, at)
        while at < end:
            _, inner, after = _tlv(der, at)
            _, pair, _ = _tlv(der, inner)
            _, start, stop = _tlv(der, pair)
            if der[start:stop] == b"\x55\x04\x03":
                _, start, stop = _tlv(der, stop)
                return der[start:stop].decode("ascii")
            at = after
    except (IndexError, ValueError):
        pass
    return ""


def _tls() -> ssl.SSLContext:
    # Printers use certificates from a private authority and carry no host name.
    # Identity is pinned to the certificate seen when the operator added the printer.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    # Some P2S firmware does not answer a TLS 1.3 hello.
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


async def _dial(host: str, port: int, seconds=6):
    async with asyncio.timeout(seconds):
        reader, writer = await asyncio.open_connection(host, port, ssl=_tls(), limit=_MAX_PACKET)
    der = writer.get_extra_info("ssl_object").getpeercert(True) or b""
    return reader, writer, common_name(der), hashlib.sha256(der).hexdigest()


async def _hang_up(writer):
    writer.close()
    with contextlib.suppress(OSError, TimeoutError):
        async with asyncio.timeout(1):
            await writer.wait_closed()


async def identify(host: str) -> tuple[str, str]:
    """Return the serial number and certificate digest. Sends no credentials."""
    try:
        _, writer, name, digest = await _dial(host, MQTT_PORT)
    except (OSError, TimeoutError):
        raise PrinterError(
            "No Bambu printer answered at that address. Check that it is on and on the same network."
        ) from None
    await _hang_up(writer)
    return _serial(name), digest


async def camera_identity(host: str, serial: str) -> str:
    """Certificate digest of the built-in camera, pinned when the operator enters a code."""
    try:
        port = CAMERA_PORT if serial[:3] in _JPEG_MODELS else VIDEO_PORT
        _, writer, _, digest = await _dial(host, port)
    except (OSError, TimeoutError):
        return ""
    await _hang_up(writer)
    return digest


def networks(*hosts) -> list[IPv4Network]:
    """At most two private /24 networks, taken from addresses already in use here."""
    found = []
    for host in hosts:
        try:
            addr = ip_address(host)
        except ValueError:
            continue
        if addr.version != 4 or not addr.is_private or addr.is_loopback or addr.is_link_local:
            continue
        net = IPv4Network(f"{addr}/24", strict=False)
        if net not in found:
            found.append(net)
    return found[:2]


async def discover(hosts) -> list[dict]:
    """Look for a Bambu certificate on the MQTT port. Broadcasts don't reach a Docker bridge."""
    slots = asyncio.Semaphore(64)

    async def probe(host):
        async with slots:
            try:
                async with asyncio.timeout(1.5):
                    _, writer = await asyncio.open_connection(host, MQTT_PORT)
                writer.close()
                serial, _ = await identify(host)
            except (OSError, TimeoutError, PrinterError):
                return None
        return dict(host=host, serial=serial, model=model_name(serial)) if serial else None

    rows = await asyncio.gather(*(probe(str(host)) for host in hosts))
    unique = {row["serial"]: row for row in rows if row}
    return sorted(unique.values(), key=lambda row: (row["model"], row["host"]))


# --- MQTT 3.1.1, limited to one report topic and one request topic


def _text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack(">H", len(raw)) + raw


def _packet(kind: int, body: bytes = b"") -> bytes:
    size, head = len(body), bytearray([kind])
    while True:
        size, digit = divmod(size, 128)
        head.append(digit | (0x80 if size else 0))
        if not size:
            return bytes(head) + body


async def _read_packet(reader) -> tuple[int, bytes]:
    kind = (await reader.readexactly(1))[0]
    size = 0
    for shift in range(0, 28, 7):
        digit = (await reader.readexactly(1))[0]
        size |= (digit & 0x7F) << shift
        if not digit & 0x80:
            break
    else:
        raise PrinterError("Unexpected reply from the printer.")
    if size > _MAX_PACKET:
        raise PrinterError("Printer report exceeds the size limit.")
    return kind, await reader.readexactly(size)


def _merge(old: dict, new: dict) -> dict:
    # P1 and A1 printers send only changed values after the first full report.
    out = dict(old)
    for key, value in new.items():
        both = isinstance(value, dict) and isinstance(out.get(key), dict)
        out[key] = _merge(out[key], value) if both else value
    return out


class _AccessDenied(PrinterError):
    pass


class _Link:
    """One shared session per printer. Closes itself when nobody is watching."""

    def __init__(self, key):
        self.key = key
        _, self.host, self.serial, self.code, self.fingerprint = key
        self.report = {}
        self.report_time = 0.0
        self.replies = {}
        self.error = None
        self.writer = None
        self.numbers = count(1)
        self.used = time.monotonic()
        self.changed = asyncio.Condition()
        self.task = asyncio.create_task(self._run())

    async def _signal(self):
        async with self.changed:
            self.changed.notify_all()

    async def _run(self):
        delay = 2
        try:
            while time.monotonic() - self.used < IDLE:
                try:
                    await self._session()
                except PrinterError as exc:
                    self.error = exc
                except (OSError, TimeoutError, asyncio.IncompleteReadError):
                    self.error = PrinterError("Printer offline. Check its power and network address.")
                if self.report:
                    delay = 2
                self.report, self.writer = {}, None
                await self._signal()
                # Hold a rejected code. Editing the printer starts a new session at once.
                await asyncio.sleep(300 if isinstance(self.error, _AccessDenied) else delay)
                delay = min(60, delay * 2)
        finally:
            if _links.get(self.key) is self:
                del _links[self.key]

    async def _session(self):
        reader, writer, _, digest = await _dial(self.host, MQTT_PORT)
        try:
            # Compare identity before the access code leaves this server.
            if not hmac.compare_digest(digest, self.fingerprint):
                raise PrinterError(
                    "This address now belongs to a different device, or the printer's certificate "
                    "changed. Edit the printer and enter its access code again."
                )
            login = _text("MQTT") + b"\x04\xc2" + struct.pack(">H", 60)
            login += _text("forgeslice-" + hashlib.sha256(repr(self.key).encode()).hexdigest()[:10])
            login += _text("bblp") + _text(self.code)
            writer.write(_packet(0x10, login))
            async with asyncio.timeout(8):
                kind, body = await _read_packet(reader)
            if kind != 0x20 or len(body) != 2:
                raise PrinterError("Unexpected reply from the printer.")
            if body[1] in (4, 5):
                raise _AccessDenied("Access code not accepted. Check the code on the printer's screen.")
            if body[1]:
                raise PrinterError("The printer refused the connection. Restart it and try again.")
            writer.write(_packet(0x82, b"\x00\x01" + _text(f"device/{self.serial}/report") + b"\x00"))
            self.writer = writer
            self.publish("pushing", "pushall", version=1, push_target=1)
            pinger = asyncio.create_task(self._ping(writer))
            try:
                while True:
                    async with asyncio.timeout(50):
                        kind, body = await _read_packet(reader)
                    if kind >> 4 == 3:
                        await self._message(kind, body, writer)
            finally:
                pinger.cancel()
        finally:
            self.writer = None
            await _hang_up(writer)

    async def _ping(self, writer):
        while True:
            await asyncio.sleep(20)
            if time.monotonic() - self.used > IDLE:
                writer.close()
                return
            writer.write(_packet(0xC0))

    async def _message(self, kind, body, writer):
        if len(body) < 2:
            return
        start = 2 + int.from_bytes(body[:2])
        if kind & 6:
            writer.write(_packet(0x40, body[start : start + 2]))
            start += 2
        try:
            data = json.loads(body[start:])
        except (ValueError, RecursionError):
            return
        for section in ("print", "system"):
            part = _mapping(_mapping(data).get(section))
            if part.get("command") == "push_status":
                self.report = _merge(self.report, part)
                self.report_time = time.monotonic()
                if "gcode_state" in self.report:
                    self.error = None
            elif "result" in part and str(part.get("sequence_id")) in self.replies:
                self.replies[str(part["sequence_id"])] = part
        await self._signal()

    def publish(self, section, command, **fields) -> str:
        if not self.writer or self.writer.is_closing():
            raise PrinterError("Printer offline. Check its power and network address.")
        number = str(next(self.numbers))
        payload = {section: {"sequence_id": number, "command": command, **fields}}
        topic = _text(f"device/{self.serial}/request")
        self.writer.write(_packet(0x30, topic + json.dumps(payload).encode()))
        return number

    async def snapshot(self, seconds=10) -> dict:
        """Current merged report. Waits only while the first one is on its way."""
        self.used = time.monotonic()
        try:
            async with asyncio.timeout(seconds), self.changed:
                await self.changed.wait_for(lambda: "gcode_state" in self.report or self.error)
        except TimeoutError:
            raise PrinterError("The printer connected but sent no status. Try again.") from None
        if "gcode_state" not in self.report:
            raise self.error
        return self.report

    async def command(self, section, command, done, **fields):
        """Send once. Confirm from the reply or the reported state, and never repeat it."""
        number = self.publish(section, command, **fields)
        self.replies[number] = None
        try:
            async with asyncio.timeout(10), self.changed:
                await self.changed.wait_for(
                    lambda: self.replies[number] or done(self.report) or not self.writer
                )
        except TimeoutError:
            pass
        finally:
            reply = self.replies.pop(number)
        if reply and str(reply.get("result")).lower() not in ("success", "ok"):
            if "verif" in str(reply.get("reason")).lower():
                raise PrinterError(_DEVELOPER)
            raise PrinterError("The printer rejected that command. Check its screen.")
        if not reply and not done(self.report):
            raise PrinterError("Command not confirmed. Check the printer before trying again.")


_links: dict[tuple, _Link] = {}


def _link(config) -> _Link:
    key = (
        id(asyncio.get_running_loop()),
        *(config[name] for name in ("url", "serial", "api_key", "fingerprint")),
    )
    link = _links.get(key)
    if link is None or link.task.done():
        link = _links[key] = _Link(key)
    return link


async def disconnect(config: dict):
    """Drop sessions for a printer after it is edited or removed."""
    for key, link in list(_links.items()):
        if link.serial == config.get("serial") and key[0] == id(asyncio.get_running_loop()):
            link.task.cancel()
            await asyncio.gather(link.task, return_exceptions=True)


async def disconnect_all():
    for link in list(_links.values()):
        await disconnect({"serial": link.serial})


# --- Printer interface shared with Moonraker


def _reading(value):
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            value = float(value)
    return _number(value)


def _lights(report) -> dict:
    """Chamber lights by node. H2 printers can report a second one."""
    rows = report.get("lights_report")
    rows = [_mapping(row) for row in rows] if isinstance(rows, list) else []
    return {
        row["node"]: row.get("mode") != "off"
        for row in rows
        if row.get("node") in ("chamber_light", "chamber_light2")
    }


def _packed(value) -> tuple:
    """H2 printers pack a reading in the low half and its target in the high half."""
    return (value & 0xFFFF, value >> 16 & 0xFFFF) if type(value) is int and value >= 0 else (None, None)


def _nozzles(report):
    """Both nozzles on H2C, H2D and X2D. The older fields only follow the active one."""
    rows = _mapping(_mapping(report.get("device")).get("extruder")).get("info")
    found = {}
    for row in rows if isinstance(rows, list) else []:
        now, target = _packed(_mapping(row).get("temp"))
        if now is not None and row.get("id") in (0, 1):
            found[row["id"]] = dict(now=now, target=target)
    return dict(right=found[0], left=found[1]) if len(found) == 2 else None


def _camera_ready(serial, report) -> bool:
    """RTSPS printers report "disable" until LAN live view is turned on at the printer."""
    address = _mapping(report.get("ipcam")).get("rtsp_url")
    return serial[:3] in _JPEG_MODELS or (isinstance(address, str) and address.startswith("rtsp"))


def locked(report) -> bool:
    """True when the firmware wants commands signed by Bambu software."""
    try:
        return bool(int(str(report.get("fun")), 16) & _LOCKED)
    except ValueError:
        return False


def validate_config(config: dict) -> dict:
    config = dict(config, machine=MACHINE, url=address(config.get("url", "")))
    if not _serial(config.get("serial")):
        raise PrinterError("Enter the serial number shown on the printer.")
    if not re.fullmatch(r"[A-Za-z0-9]{4,32}", config.get("api_key") or ""):
        raise PrinterError("Enter the access code from the printer's network settings.")
    if not re.fullmatch(r"[0-9a-f]{64}", config.get("fingerprint") or ""):
        raise PrinterError("Printer identity missing. Add the printer again.")
    for name in ("camera_url", "snapshot_url"):
        if config.get(name):
            config[name] = str(_url(config[name], camera=True))
    return config


class BambuPrinter(Printer):
    def __init__(self, config: dict, *, transport=None):
        self.config = validate_config(config)
        self.url = "bambu://" + self.config["url"]
        self.transport = transport

    async def verify(self):
        """Sign in with the access code and wait for a real report. Raises on failure."""
        await _link(self.config).snapshot(20)

    async def status(self) -> dict:
        out = self._base_status()
        # Bambu reports no elapsed time. "controls" limits what Live offers.
        out.update(elapsed=None, controls=False, speed_level=None, nozzles=None)
        manual = bool(self.config.get("camera_url") or self.config.get("snapshot_url"))
        try:
            data = await _link(self.config).snapshot()
        except PrinterError as exc:
            out["message"] = str(exc)
            return out
        raw = data["gcode_state"]
        state = _STATES.get(raw, "busy") if isinstance(raw, str) else "busy"
        fault = _number(data.get("print_error"), 0)
        if raw == "FAILED":
            state = "cancelled" if fault in (0, _CANCELLED) else "error"
        elif state == "busy":
            out["message"] = "Print state unknown. Check the printer's screen."
        if fault and fault != _CANCELLED:
            code = f"{int(fault) & 0xFFFFFFFF:08X}"
            out["message"] = f"Printer reports {code[:4]}-{code[4:]}. Check its screen for details."
        elif locked(data):
            out["message"] = _DEVELOPER
        active = state in ("printing", "paused")
        progress = max(0, min(1, (_reading(data.get("mc_percent")) or 0) / 100))
        remaining = _reading(data.get("mc_remaining_time"))
        name = data.get("subtask_name") or data.get("gcode_file")
        chamber = _reading(data.get("chamber_temper"))
        packed, _ = _packed(
            _mapping(_mapping(_mapping(data.get("device")).get("ctc")).get("info")).get("temp")
        )
        if packed is not None:
            chamber = packed
        out.update(
            online=True,
            state=state,
            ready=state in ("standby", "complete", "cancelled"),
            controls=not locked(data),
            filename=name.rsplit("/", 1)[-1][:256] if isinstance(name, str) else "",
            progress=1.0 if state == "complete" else progress if active else 0.0,
            eta=round(remaining * 60) if active and remaining is not None else None,
            layer=_reading(data.get("layer_num")) if active else None,
            layers=_reading(data.get("total_layer_num")) if active else None,
            nozzle=_reading(data.get("nozzle_temper")),
            nozzle_target=_reading(data.get("nozzle_target_temper")),
            nozzles=_nozzles(data),
            bed=_reading(data.get("bed_temper")),
            bed_target=_reading(data.get("bed_target_temper")),
            chamber=None if chamber == 5 else chamber,  # placeholder without a sensor
            speed=round(_reading(data.get("spd_mag")) or 100),
            speed_level=_reading(data.get("spd_lvl")),
            fan=round((_reading(data.get("cooling_fan_speed")) or 0) / 15 * 100),
            light=any(_lights(data).values()) if _lights(data) else None,
            camera=manual or _camera_ready(self.config["serial"], data),
        )
        out["snapshot"] = out["camera"]
        return out

    async def console(self) -> list[dict]:
        raise PrinterError("Bambu printers don't have a Moonraker console.")

    async def upload(self, path, filename):
        raise PrinterError("Send Bambu prints from Orca desktop.")

    async def start(self, filename, checksum):
        raise PrinterError("Send Bambu prints from Orca desktop.")

    async def control(self, action: str, params: dict | None = None, *, pause_guard=None) -> dict:
        params = {} if params is None else params
        if not isinstance(params, dict) or action not in ("pause", "resume", "cancel", "light", "speed"):
            raise PrinterError("This control isn't available on Bambu printers.")
        on, level = params.get("on"), params.get("level")
        if action == "light" and type(on) is not bool:
            raise PrinterError("Select light on or off.")
        if action == "speed" and (type(level) is not int or not 1 <= level <= 4):
            raise PrinterError("Choose Silent, Standard, Sport or Ludicrous.")
        link = _link(self.config)
        async with self._exclusive():
            data = await link.snapshot()
            if pause_guard is not None:
                # snapshot() reuses the shared MQTT report. Never act on a stalled feed.
                current = await self.status()
                if (action != "pause" or time.monotonic() - link.report_time > 20
                        or not pause_guard(current)):
                    raise PrinterError("Print or monitor changed. Pause skipped.")
            if action == "light":
                if not _lights(data):
                    raise PrinterError("This printer does not report a chamber light.")
                for node in _lights(data):
                    await link.command(
                        "system",
                        "ledctrl",
                        lambda r, node=node: _lights(r).get(node) is on,
                        led_node=node,
                        led_mode="on" if on else "off",
                        led_on_time=500,
                        led_off_time=500,
                        loop_times=1,
                        interval_time=1000,
                    )
                return {"ok": True}
            if locked(data):
                raise PrinterError(_DEVELOPER)
            allowed = {"pause": ("RUNNING",), "resume": ("PAUSE",)}.get(action, ("RUNNING", "PAUSE"))
            if data["gcode_state"] not in allowed:
                raise PrinterError("This control is unavailable in the current printer state.")
            if action == "speed":
                await link.command(
                    "print", "print_speed", lambda r: r.get("spd_lvl") == level, param=str(level)
                )
            else:
                reached = {
                    "pause": ("PAUSE",),
                    "resume": ("RUNNING",),
                    "cancel": ("FAILED", "IDLE", "FINISH"),
                }[action]
                await link.command(
                    "print",
                    "stop" if action == "cancel" else action,
                    lambda r: r.get("gcode_state") in reached,
                    param="",
                )
        return {"ok": True}

    async def _cameras(self, client):
        stream, snapshot = self.config.get("camera_url"), self.config.get("snapshot_url")
        if not stream and not snapshot:
            return _BUILTIN, None
        return stream or None, snapshot or None

    async def _frames(self, stream, still):
        if stream != _BUILTIN:
            async for frame in super()._frames(stream, still):
                yield frame
            return
        jpeg = self.config["serial"][:3] in _JPEG_MODELS
        path = ""
        if not jpeg:
            camera = _mapping((await _link(self.config).snapshot()).get("ipcam"))
            path = bambu_video.stream_path(camera.get("rtsp_url"))
        try:
            port = CAMERA_PORT if jpeg else VIDEO_PORT
            reader, writer, _, digest = await _dial(self.config["url"], port)
            try:
                # A matching serial number alone proves nothing. Anyone can put it in a certificate.
                if digest not in (self.config["fingerprint"], self.config.get("camera_fingerprint")):
                    raise PrinterError(
                        "Camera identity doesn't match this printer. Edit it and enter the access code again."
                    )
                if not jpeg:
                    video = bambu_video.frames(reader, writer, path, "bblp", self.config["api_key"])
                    async with contextlib.aclosing(video):
                        async for frame in video:
                            yield frame
                    return
                login = struct.pack("<4I", 0x40, 0x3000, 0, 0)
                login += struct.pack("32s32s", b"bblp", self.config["api_key"].encode())
                writer.write(login)
                while True:
                    async with asyncio.timeout(12):
                        size = struct.unpack("<I", (await reader.readexactly(16))[:4])[0]
                        if not 4 <= size <= _MAX_FRAME:
                            raise PrinterError("Invalid camera frame.")
                        frame = await reader.readexactly(size)
                    if not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
                        raise PrinterError("Invalid camera frame.")
                    yield frame
            finally:
                await _hang_up(writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            raise PrinterError("Camera unavailable. Check LAN Mode Liveview on the printer.") from None
