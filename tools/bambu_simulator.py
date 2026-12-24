"""Loopback Bambu LAN simulator. Implements only what ForgeSlice reads and sends.

It never contacts a printer. Start with ``python -m tools.bambu_simulator`` and add
127.0.0.1 with access code 12345678 while ForgeSlice runs on the same host.
"""

import argparse
import asyncio
import json
import ssl
import struct
import subprocess
import tempfile
from pathlib import Path

from app.bambu import _packet, _read_packet, _text

CODE = "12345678"
SERIAL = "01P00A000000001"
FRAME = Path(__file__).resolve().parents[1] / "static/gallery/helix.webp"


def certificate(folder: Path, serial=SERIAL) -> ssl.SSLContext:
    key, cert = folder / "key.pem", folder / "cert.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", key]
        + ["-out", cert, "-subj", f"/O=Simulated/CN={serial}"],
        check=True,
        capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def jpeg() -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.open(FRAME).convert("RGB").save(out, "JPEG")
    return out.getvalue()


class Simulator:
    def __init__(self, *, serial=SERIAL, locked=False, silent=False):
        self.serial, self.silent = serial, silent
        self.connections, self.logins, self.commands = 0, [], []
        self.writers = set()
        self.report = {
            "command": "push_status",
            "gcode_state": "RUNNING",
            "subtask_name": "Simulated part",
            "mc_percent": 42,
            "mc_remaining_time": 65,
            "layer_num": 50,
            "total_layer_num": 120,
            "nozzle_temper": 219.8,
            "nozzle_target_temper": 220,
            "bed_temper": 60,
            "bed_target_temper": 60,
            "chamber_temper": 5,
            "cooling_fan_speed": "15",
            "spd_mag": 100,
            "spd_lvl": 2,
            "print_error": 0,
            "lights_report": [{"node": "chamber_light", "mode": "on"}],
            "fun": "3EC1AFFF9CFF" if locked else "3EC18FFF9CFF",
        }

    @property
    def locked(self):
        return bool(int(self.report["fun"], 16) & 0x20000000)

    async def send(self, writer, data):
        body = _text(f"device/{self.serial}/report") + json.dumps(data).encode()
        writer.write(_packet(0x30, body))
        await writer.drain()

    async def change(self, **values):
        """Like a P1, send only the changed values."""
        self.report.update(values)
        for writer in list(self.writers):
            await self.send(writer, {"print": {"command": "push_status", **values}})

    async def mqtt(self, reader, writer):
        self.connections += 1
        try:
            _, body = await _read_packet(reader)
            at, fields = 10, []
            while at < len(body):
                size = int.from_bytes(body[at : at + 2])
                fields.append(body[at + 2 : at + 2 + size].decode())
                at += 2 + size
            self.logins.append(tuple(fields[1:]))
            if fields[1:] != ["bblp", CODE]:
                writer.write(_packet(0x20, b"\x00\x05"))
                return
            writer.write(_packet(0x20, b"\x00\x00"))
            self.writers.add(writer)
            while True:
                kind, body = await _read_packet(reader)
                if kind == 0x82:
                    writer.write(_packet(0x90, body[:2] + b"\x00"))
                elif kind == 0xC0:
                    writer.write(_packet(0xD0))
                elif kind >> 4 == 3:
                    await self.request(writer, json.loads(body[2 + int.from_bytes(body[:2]) :]))
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            self.writers.discard(writer)
            writer.close()

    async def request(self, writer, data):
        ((section, body),) = data.items()
        name = body["command"]
        if name == "pushall":
            await self.send(writer, {"print": self.report})
            return
        self.commands.append(body)
        if self.silent:
            return
        if self.locked and section == "print":
            reply = {"result": "failed", "reason": "mqtt message verify failed"}
            await self.send(writer, {section: {**body, **reply}})
            return
        await self.send(writer, {section: {**body, "result": "success", "reason": "success"}})
        if name == "ledctrl":
            lights = {row["node"]: row["mode"] for row in self.report["lights_report"]}
            lights[body["led_node"]] = body["led_mode"]
            await self.change(lights_report=[dict(node=k, mode=v) for k, v in lights.items()])
        elif name == "print_speed":
            level = int(body["param"])
            await self.change(spd_lvl=level, spd_mag=(50, 100, 124, 166)[level - 1])
        elif name in ("pause", "resume", "stop"):
            state = {"pause": "PAUSE", "resume": "RUNNING", "stop": "FAILED"}[name]
            await self.change(gcode_state=state)

    async def camera(self, reader, writer):
        try:
            login = await reader.readexactly(80)
            user, code = struct.unpack("32s32s", login[16:])
            if (user.rstrip(b"\0"), code.rstrip(b"\0")) != (b"bblp", CODE.encode()):
                return
            frame = await asyncio.to_thread(jpeg)
            while True:
                writer.write(struct.pack("<4I", len(frame), 0, 1, 0) + frame)
                await writer.drain()
                await asyncio.sleep(1)
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def start(self, context, host="127.0.0.1", ports=(8883, 6000)):
        self.servers = [
            await asyncio.start_server(handler, host, port, ssl=context)
            for handler, port in zip((self.mqtt, self.camera), ports, strict=True)
        ]
        return [server.sockets[0].getsockname()[1] for server in self.servers]

    async def stop(self):
        for server in self.servers:
            server.close()
        for writer in list(self.writers):
            writer.close()


async def main(args):
    with tempfile.TemporaryDirectory() as folder:
        simulator = Simulator(locked=args.locked)
        if args.h2c:
            simulator.serial = "31B00A000000001"
            nozzles = [{"id": 0, "temp": 41}, {"id": 1, "temp": (220 << 16) | 219}]
            simulator.report["device"] = {
                "extruder": {"info": nozzles},
                "ctc": {"info": {"temp": 38}},
            }
        await simulator.start(certificate(Path(folder), simulator.serial))
        print(f"Simulated {'H2C' if args.h2c else 'P1S'} on 127.0.0.1 · access code {CODE}", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--locked", action="store_true", help="act like Developer Mode is off")
    parser.add_argument("--h2c", action="store_true", help="act like an H2C with two nozzles")
    try:
        asyncio.run(main(parser.parse_args()))
    except KeyboardInterrupt:
        pass
