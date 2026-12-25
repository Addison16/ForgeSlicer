"""Single-printer Moonraker simulator for a local ForgeSlice dry run.

Run from the repository root with python -m tools.simulator --port 17125.
Nothing here contacts a printer or executes uploaded G-code.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import re
import time
from collections import deque
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse

MAX_UPLOAD = 128 * 1024**2
STATIC = Path(__file__).resolve().parents[1] / "static"


@dataclass
class Machine:
    duration: float = 120
    queue: bool = False
    corrupt: bool = False
    state: str = "standby"
    name: str = ""
    file: bytes = b""
    last: float = field(default_factory=time.monotonic)
    elapsed: float = 0
    advanced: float = 0
    speed: int = 100
    light: bool = True
    layers: int = 120
    filament: float = 0
    prints: list = field(default_factory=list)
    messages: deque = field(default_factory=lambda: deque(maxlen=100))

    def log(self, message, kind="response"):
        self.messages.append(dict(time=time.time(), type=kind, message=message))

    def begin(self):
        self.elapsed = self.advanced = 0
        self.state = "printing"
        self.prints.append(
            dict(
                job_id=f"{len(self.prints) + 1:06X}",
                filename=self.name,
                status="in_progress",
                start_time=time.time(),
                end_time=None,
            )
        )

    def record(self):
        """Keep the newest history entry in step with the simulated print."""
        if not self.prints or self.prints[-1]["status"] != "in_progress":
            return
        row = self.prints[-1]
        row.update(
            print_duration=self.elapsed,
            total_duration=self.elapsed,
            filament_used=self.progress * self.filament,
        )
        ended = {"complete": "completed", "cancelled": "cancelled", "shutdown": "klippy_shutdown"}
        if self.state in ended:
            row.update(status=ended[self.state], end_time=time.time())

    def tick(self):
        now = time.monotonic()
        if self.state == "printing":
            dt = now - self.last
            self.elapsed += dt
            self.advanced += dt * self.speed / 100
            if self.advanced >= self.duration:
                self.state = "complete"
                self.log("// Simulated print complete")
        self.last = now
        self.record()

    @property
    def progress(self):
        return min(1, self.advanced / self.duration)

    def status(self):
        self.tick()
        active = self.state in ("printing", "paused")
        pct = min(1, self.advanced / 6) if active else 0
        return {
            "webhooks": {"state": "shutdown" if self.state == "shutdown" else "ready"},
            "display_status": {"message": "Simulated print in progress" if active else ""},
            "print_stats": {
                "filename": self.name if self.state != "standby" else "",
                "state": self.state,
                "message": "",
                "total_duration": self.elapsed,
                "print_duration": self.elapsed,
                "info": {
                    "current_layer": min(self.layers, int(self.progress * self.layers) + 1)
                    if active
                    else None,
                    "total_layer": self.layers if active else None,
                },
            },
            "idle_timeout": {"state": "Printing" if active else "Ready"},
            "virtual_sdcard": {"progress": self.progress, "is_active": self.state == "printing"},
            "pause_resume": {"is_paused": self.state == "paused"},
            "extruder": {"temperature": round(23.8 + 191 * pct, 1), "target": 215 if active else 0},
            "heater_bed": {"temperature": round(23.9 + 36 * pct, 1), "target": 60 if active else 0},
            "temperature_sensor chamber_temp": {"temperature": round(23.5 + 8 * pct, 1)},
            "gcode_move": {"speed_factor": self.speed / 100},
            "fan": {"speed": 0.7 if active else 0.0},
            "output_pin light_pin": {"value": int(self.light)},
        }


class SimCamera:
    """The picture is explicitly marked as synthetic and never claims to show the user's file."""

    def __init__(self):
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError:
            raise RuntimeError("Install Pillow for simulator video or pass --no-camera.") from None
        self.draw = ImageDraw.Draw
        source = Image.open(STATIC / "gallery" / "helix.webp").convert("RGB")
        self.base = Image.new("RGB", (768, 432), "#111317")
        self.base.paste(source.resize((432, 432)), (168, 0))
        self.off = self.base.point(lambda p: int(p * 0.28))
        self.font = ImageFont.truetype(str(STATIC / "fonts" / "Manrope.ttf"), 22)
        self.label = ImageFont.truetype(str(STATIC / "fonts" / "Manrope.ttf"), 16)

    def frame(self, machine: Machine) -> bytes:
        machine.tick()
        img = (self.base if machine.light else self.off).copy()
        draw = self.draw(img, "RGBA")
        hot, white = "#FF794D", "#ffffff"
        draw.rounded_rectangle((20, 18, 206, 58), radius=12, fill="#23272C")
        draw.ellipse((33, 32, 45, 44), fill=hot if int(time.monotonic() * 2) % 2 else "#ca5837")
        draw.text((56, 38), "SIMULATED FEED", anchor="lm", font=self.label, fill=white)
        draw.text((742, 38), time.strftime("%H:%M:%S"), anchor="rm", font=self.font, fill=white)
        if machine.state in ("printing", "paused"):
            line = 389 - int(machine.progress * 349)
            draw.rectangle((168, 0, 600, line), fill=(10, 11, 15, 150))
            draw.line((168, line, 600, line), fill=hot, width=2)
        draw.text((24, 386), machine.state.capitalize(), anchor="lm", font=self.font, fill=white)
        draw.text((742, 386), f"{machine.progress:.0%}", anchor="rm", font=self.font, fill=white)
        draw.rounded_rectangle((24, 410, 744, 415), radius=2, fill="#55585B")
        if machine.progress:
            draw.rectangle((24, 410, 24 + int(machine.progress * 720), 415), fill=hot)
        buf = BytesIO()
        img.save(buf, "JPEG", quality=82)
        return buf.getvalue()


def make_app(*, duration=120, queue=False, corrupt=False, camera=True) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    machine = Machine(duration, queue, corrupt)
    app.state.machine = machine
    machine.log("// Simulator ready")

    @app.get("/server/gcode_store")
    async def gcode_store(count: int = 100):
        machine.tick()
        return {"result": {"gcode_store": list(machine.messages)[-max(1, min(count, 100)) :]}}

    cam = SimCamera() if camera else None

    @app.get("/")
    def info():
        return {
            "mode": "simulator",
            "state": machine.state,
            "notice": "Simulation only. No printers connected.",
        }

    @app.post("/printer/objects/query")
    async def objects(payload: dict):
        data = machine.status()
        return {
            "result": {
                "eventtime": time.monotonic(),
                "status": {k: data[k] for k in payload["objects"] if k in data},
            }
        }

    @app.get("/server/job_queue/status")
    async def queued():
        jobs = [{"filename": "example.gcode", "job_id": "42"}] if machine.queue else []
        return {"result": {"queued_jobs": jobs, "queue_state": "paused"}}

    @app.get("/server/history/list")
    async def history(limit: int = 50, start: int = 0, order: str = "desc"):
        machine.tick()
        rows = machine.prints[::-1] if order == "desc" else machine.prints
        return {"result": {"count": len(rows), "jobs": rows[start : start + limit]}}

    @app.get("/server/webcams/list")
    async def cameras():
        cams = (
            [
                {
                    "enabled": True,
                    "name": "Simulation",
                    "service": "mjpegstreamer",
                    "stream_url": "/webcam/?action=stream",
                    "snapshot_url": "/webcam/?action=snapshot",
                }
            ]
            if cam
            else []
        )
        return {"result": {"webcams": cams}}

    @app.get("/webcam/")
    async def webcam(action: str):
        if cam is None or action not in ("snapshot", "stream"):
            raise HTTPException(404)
        if action == "snapshot":
            return Response(cam.frame(machine), media_type="image/jpeg")

        async def video():
            while True:
                frame = cam.frame(machine)
                yield (
                    b"--simframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(frame)).encode()
                    + b"\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
                await asyncio.sleep(0.25)

        return StreamingResponse(video(), media_type="multipart/x-mixed-replace; boundary=simframe")

    @app.post("/server/files/upload", status_code=201)
    async def upload(
        file: UploadFile, root: str = Form(), checksum: str = Form(), start: str = Form(alias="print")
    ):
        machine.tick()
        if machine.state in ("printing", "paused"):
            raise HTTPException(409, "Only one file is kept in the simulator.")
        if (
            root != "gcodes"
            or start != "false"
            or not file.filename
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+\.gcode", file.filename)
        ):
            raise HTTPException(400, "Expected an upload without start.")
        if not file.size or file.size > MAX_UPLOAD:
            raise HTTPException(413)
        data = await file.read()
        if hashlib.sha256(data).hexdigest() != checksum:
            raise HTTPException(422)
        layers = re.search(rb"SET_PRINT_STATS_INFO TOTAL_LAYER=(\d{1,7})", data[:65536])
        machine.layers = max(1, int(layers[1])) if layers else 120
        used = re.search(rb"^; filament used \[mm\] = ([\d.]{1,12})", data, re.M)
        machine.filament = float(used[1]) if used else 1000.0
        machine.name = file.filename
        machine.file = data
        return {
            "item": {"root": root, "path": file.filename, "size": len(data)},
            "print_started": False,
            "print_queued": False,
            "action": "create_file",
        }

    @app.get("/server/files/gcodes/{name}")
    async def download(name: str):
        if not machine.file or name != machine.name:
            raise HTTPException(404)
        return Response(
            machine.file if not machine.corrupt else b"; simulated change\n",
            media_type="application/octet-stream",
        )

    @app.post("/printer/print/start")
    async def start(payload: dict):
        machine.tick()
        if payload.get("filename") != machine.name or not machine.file:
            raise HTTPException(404)
        if machine.state not in ("standby", "complete", "cancelled") or machine.queue:
            raise HTTPException(409)
        machine.begin()
        machine.log("// Simulated print started")
        return {"result": "ok"}

    @app.post("/printer/print/{action}")
    async def control(action: str):
        machine.tick()
        states = {
            ("pause", "printing"): "paused",
            ("resume", "paused"): "printing",
            ("cancel", "printing"): "cancelled",
            ("cancel", "paused"): "cancelled",
        }
        if (action, machine.state) not in states:
            raise HTTPException(409)
        machine.state = states[action, machine.state]
        machine.record()
        machine.log("// Simulated print " + machine.state)
        return {"result": "ok"}

    @app.post("/printer/gcode/script")
    async def script(payload: dict):
        machine.tick()
        command = payload["script"]
        if match := re.fullmatch(r"M220 S(\d{1,3})", command):
            machine.speed = max(10, min(150, int(match[1])))
        elif match := re.fullmatch(r"SET_PIN PIN=light_pin VALUE=([01])", command):
            machine.light = match[1] == "1"
        else:
            raise HTTPException(400)
        machine.log(command, "command")
        return {"result": "ok"}

    @app.post("/printer/emergency_stop")
    async def stop():
        machine.tick()
        machine.state = "shutdown"
        machine.record()
        machine.log("!! Simulator shutdown")
        return {"result": "ok"}

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address, default is loopback only")
    parser.add_argument("--port", default=17125, type=int)
    parser.add_argument("--duration", default=120, type=int, help="Simulated job duration in seconds")
    parser.add_argument("--queue", action="store_true", help="Simulate another job waiting in Moonraker")
    parser.add_argument(
        "--corrupt", action="store_true", help="Return changed bytes to test verification"
    )
    parser.add_argument("--no-camera", action="store_true", help="Disable synthetic webcam and Pillow")
    args = parser.parse_args()
    if args.duration < 1:
        parser.error("duration must be positive")
    print("ForgeSlice simulator only. No physical device. Keep this port private.", flush=True)
    uvicorn.run(
        make_app(
            duration=args.duration, queue=args.queue, corrupt=args.corrupt, camera=not args.no_camera
        ),
        host=args.host,
        port=args.port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
