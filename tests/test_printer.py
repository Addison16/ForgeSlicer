"""Moonraker HTTP contract tests. No network access or real print commands."""

import asyncio
import hashlib
import json
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx

from app.printer import Printer, PrinterError, StartBlocked, validate_config

GCODE = b"; ForgeSlice test file\n"
SHA = hashlib.sha256(GCODE).hexdigest()
FILE = "ForgeSlice-d21ac2-ff78.gcode"
JPEG = b"\xff\xd8\xff\xe0test\xff\xd9"
BASE = dict(name="Workshop", machine="k1max", id="main", url="http://k1.local:7125/", api_key="test-key")


class FakeStream(httpx.AsyncByteStream):
    closed = False

    async def __aiter__(self):
        frame = b"--webcam\r\nContent-Type: image/jpeg\r\nX-Evil: never-forward\r\n\r\n" + JPEG
        for chunk in (frame[:-1], frame[-1:] + b"\r\n" + frame):
            yield chunk

    async def aclose(self):
        self.closed = True


class TestMoonraker(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.objects = {
            "webhooks": {"state": "ready"},
            "print_stats": {"state": "standby", "filename": "", "info": {}},
            "virtual_sdcard": {"progress": 0, "is_active": False},
            "idle_timeout": {"state": "Ready"},
            "pause_resume": {"is_paused": False},
            "extruder": {"temperature": 204.8, "target": 205.0},
            "heater_bed": {"temperature": 59.7, "target": 60.0},
            "temperature_sensor chamber_temp": {"temperature": 32.5},
            "gcode_move": {"speed_factor": 0.85},
            "fan": {"speed": 0.5},
            "output_pin light_pin": {"value": 1},
        }
        self.queue = {"queue_state": "paused", "queued_jobs": []}
        self.cams = [
            {
                "enabled": True,
                "service": "mjpegstreamer",
                "stream_url": "/webcam/?action=stream",
                "snapshot_url": "/webcam/?action=snapshot",
            }
        ]
        self.media = FakeStream()
        self.gcode = GCODE
        self.upload = {
            "item": {"root": "gcodes", "path": FILE, "size": len(GCODE)},
            "print_started": False,
            "print_queued": False,
        }
        self.printer = self.build()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.gcode"
        self.path.write_bytes(GCODE)

    def build(self, handler=None, **updates):
        return Printer({**BASE, **updates}, transport=httpx.MockTransport(handler or self.handle))

    async def handle(self, req):
        self.calls.append(req)
        if req.url.port != 7125:
            self.assertNotIn("X-Api-Key", req.headers)
            self.assertNotIn("Cookie", req.headers)
            if "snapshot" in str(req.url):
                return httpx.Response(200, content=JPEG, headers={"Content-Type": "image/jpeg"})
            return httpx.Response(
                200,
                stream=self.media,
                headers={
                    "Content-Type": "multipart/x-mixed-replace; boundary=webcam",
                    "Set-Cookie": "secret=never-forward",
                },
            )
        self.assertEqual(req.headers.get("X-Api-Key"), "test-key")
        path = req.url.path
        if path == "/printer/objects/query":
            self.assertEqual(req.method, "POST")
            self.assertIn("print_stats", json.loads(req.content)["objects"])
            self.assertEqual(json.loads(req.content)["objects"]["display_status"], ["message"])
            result = {"status": self.objects}
        elif path == "/server/job_queue/status":
            result = self.queue
        elif path == "/server/webcams/list":
            result = {"webcams": self.cams}
        elif path == "/server/files/upload":
            self.assertEqual(req.method, "POST")
            return httpx.Response(201, json=self.upload)
        elif path == f"/server/files/gcodes/{FILE}":
            self.assertEqual(req.method, "GET")
            return httpx.Response(200, content=self.gcode)
        elif path in (
            "/printer/print/start",
            "/printer/print/pause",
            "/printer/print/resume",
            "/printer/print/cancel",
            "/printer/gcode/script",
            "/printer/emergency_stop",
        ):
            self.assertEqual(req.method, "POST")
            result = "ok"
        else:
            raise AssertionError(f"Unexpected request {req.method} {path}")
        return httpx.Response(200, json={"result": result})

    def test_invalid_configuration(self):
        for value in (
            "file:///etc/hosts",
            "rtsp://device",
            "http://user:secret@host",
            "http://host:100000",
            "http://169.254.169.254",
            "http://host/a?q=x",
            "http://host\r\nX-Api-Key:key",
            "",
            "192.168.1.40",
            "http://host#settings",
        ):
            with self.assertRaises(PrinterError, msg=value):
                validate_config({"url": value})
        with self.assertRaises(PrinterError):
            self.build(camera_url="http://foo:key@camera.local/")
        with self.assertRaises(PrinterError):
            self.build(camera_url="http://camera.local/stream?access_token=secret")
        with self.assertRaises(PrinterError):
            self.build(api_key="a\rb")
        self.assertEqual(validate_config(BASE)["url"], BASE["url"].rstrip("/"))

    async def test_read_only_console(self):
        rows = [dict(time=1, type="command", message="old") for _ in range(100)]
        rows += [
            None,
            {},
            dict(time=None, message="bad"),
            dict(time=2, type="command", message="M117 sliced"),
            dict(
                time=2.1,
                type="response",
                message="// ok\ntest-key password=secret X-Api-Key: private\nhttp://user:pass@host",
            ),
            dict(time=3, type="response", message="\x1b[31m!! stopped\x1b[0m"),
            dict(time=4, type="response", message="x" * 1500),
        ]
        payload = {"gcode_store": rows}

        async def handle(req):
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.url.path, "/server/gcode_store")
            self.assertEqual(req.url.params["count"], "100")
            self.assertEqual(req.headers["X-Api-Key"], "test-key")
            return httpx.Response(200, json={"result": payload})

        device = self.build(handle)
        entries = await device.console()
        self.assertEqual(len(entries), 97)
        self.assertEqual(entries[-4], dict(time=2, kind="command", message="M117 sliced"))
        self.assertEqual(entries[-2], dict(time=3, kind="alert", message="!! stopped"))
        self.assertEqual(len(entries[-1]["message"]), 1025)
        for secret in ("test-key", "secret", "private", "user:pass"):
            self.assertNotIn(secret, str(entries))
        payload.clear()
        with self.assertRaises(PrinterError):
            await device.console()
        payload.update(gcode_store=[])
        self.assertEqual(await device.console(), [])

    async def test_status_and_progress(self):
        s = await self.printer.status()
        self.assertTrue(s["ready"] and s["online"] and s["camera"])
        self.assertNotIn("test-key", str(s))
        self.assertNotIn("http", str(s))
        for key, value in {
            "nozzle": 204.8,
            "nozzle_target": 205,
            "bed": 59.7,
            "bed_target": 60,
            "chamber": 32.5,
            "light": True,
            "speed": 85,
            "fan": 50,
        }.items():
            self.assertEqual(s[key], value)
        self.objects["display_status"] = {"message": "M117 test-key heating"}
        self.objects["print_stats"].update(
            state="printing",
            filename=FILE,
            total_duration=75,
            print_duration=60,
            info={"total_layer": 60, "current_layer": 15},
        )
        self.objects["virtual_sdcard"].update(progress=0.25, is_active=True)
        s = await self.printer.status()
        self.assertFalse(s["ready"])
        for key, value in {
            "state": "printing",
            "display": "M117 [hidden] heating",
            "filename": FILE,
            "progress": 0.25,
            "elapsed": 75,
            "eta": 180,
            "layer": 15,
            "layers": 60,
        }.items():
            self.assertEqual(s[key], value)
        self.objects["pause_resume"]["is_paused"] = True
        self.assertEqual((await self.printer.status())["state"], "paused")

    async def test_denied_or_unreachable_printers(self):
        for status, word in ((401, "denied"), (302, "redirected"), (500, "500"), (200, "Invalid")):

            def blocked(req):
                return httpx.Response(
                    status, content=b"secret", headers={"Location": "http://evil.example/"}
                )

            s = await self.build(blocked).status()
            self.assertFalse(s["online"] or s["ready"])
            self.assertIn(word, s["message"])
            self.assertNotIn("secret", str(s))

        def timeout(req):
            raise httpx.ReadTimeout("test-key")

        s = await self.build(timeout).status()
        self.assertFalse(s["online"])
        self.assertNotIn("test-key", str(s))

    async def test_upload_is_only_multipart_and_checksum_no_queue(self):
        result = await self.printer.upload(self.path, FILE)
        self.assertEqual(result, {"filename": FILE, "checksum": SHA, "size": len(GCODE)})
        self.assertEqual(len(self.calls), 1)
        req = self.calls[0]
        body = b"Content-Type: " + req.headers["Content-Type"].encode() + b"\r\n\r\n" + req.content
        parts = BytesParser(policy=policy.default).parsebytes(body)
        fields = {p.get_param("name", header="content-disposition"): p for p in parts.iter_parts()}
        self.assertEqual(fields["print"].get_payload(), "false")
        self.assertEqual(fields["root"].get_payload(), "gcodes")
        self.assertEqual(fields["checksum"].get_payload(), SHA)
        self.assertEqual(fields["file"].get_filename(), FILE)
        self.assertEqual(fields["file"].get_payload(decode=True), GCODE)

    async def test_stream_upload_counts_only_file_bytes_before_confirmation(self):
        data = GCODE * 20000
        self.path.write_bytes(data)
        counts = []

        class StreamUpload(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                size = 0
                async for part in request.stream:
                    counts.append(printer.trace.metrics.get("bytes", 0))
                    size += len(part)
                self.length = int(request.headers["content-length"])
                self.received = size
                return httpx.Response(
                    201,
                    json={
                        "item": {"root": "gcodes", "path": FILE, "size": len(data)},
                        "print_started": False,
                        "print_queued": False,
                    },
                )

        transport = StreamUpload()
        printer = Printer(BASE, transport=transport)
        await printer.upload(self.path, FILE)
        self.assertTrue(any(0 < n < len(data) for n in counts))
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(counts[-1], printer.trace.metrics["total"])
        self.assertEqual(counts[-1], len(data))
        self.assertGreater(transport.received, counts[-1])
        self.assertEqual(transport.length, transport.received)

    async def test_progress_tracks_verification_retry_without_counting_bytes_twice(self):
        samples = []

        class Interrupted(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield GCODE[:7]
                samples.append((printer.trace.stage, printer.trace.metrics["bytes"]))
                raise httpx.ReadError("interrupted")

        class Retry(httpx.AsyncByteStream):
            async def __aiter__(self):
                samples.append((printer.trace.notice, printer.trace.metrics["bytes"]))
                yield GCODE
                samples.append((printer.trace.stage, printer.trace.metrics["bytes"]))

        def read(req):
            self.assertEqual(req.method, "GET")
            return httpx.Response(
                200,
                headers={"Content-Length": str(len(GCODE))},
                stream=Retry() if samples else Interrupted(),
            )

        printer = self.build(read)
        await printer.verify_file(self.path, FILE)
        self.assertEqual(samples, [("File check", 7), ("Retry", 0), ("File check", len(GCODE))])
        self.assertEqual(printer.trace.notice, "")

    async def test_upload_rejects_unexpected_state(self):
        for change in (
            {"print_started": True},
            {"print_queued": True},
            {"print_queued": None},
            {"item": {"root": "gcodes", "path": "wrong.gcode", "size": len(GCODE)}},
        ):
            p = self.build(lambda req: httpx.Response(201, json={**self.upload, **change}))
            with self.assertRaises(PrinterError):
                await p.upload(self.path, FILE)

    async def test_validate_filename_and_checksum_before_requests(self):
        for name in (
            "../one.gcode",
            'foo".gcode',
            "foo\n.gcode",
            "a.gcode\n",
            "invalid.cfg",
            "dir/job.gcode",
        ):
            with self.assertRaises(PrinterError):
                await self.printer.upload(self.path, name)
            with self.assertRaises(PrinterError):
                await self.printer.start(name, SHA)
        with self.assertRaises(PrinterError):
            await self.printer.start(FILE, "")
        self.assertFalse(self.calls)

    async def test_verified_start(self):
        result = await self.printer.start(FILE, SHA)
        self.assertEqual(result, {"started": True, "filename": FILE})
        self.assertEqual(self.calls[0].url.path, f"/server/files/gcodes/{FILE}")
        self.assertEqual(self.calls[-1].url.path, "/printer/print/start")
        self.assertEqual(json.loads(self.calls[-1].content), {"filename": FILE})

    async def test_readiness_retries_both_reads_and_skips_camera_discovery(self):
        paths = []

        async def interrupt(req):
            paths.append(req.url.path)
            if req.url.path == "/printer/objects/query" and paths.count(req.url.path) == 1:
                raise httpx.ReadTimeout("test-key")
            return await self.handle(req)

        self.assertTrue((await self.build(interrupt).status(for_print=True))["ready"])
        self.assertEqual(paths.count("/printer/objects/query"), 2)
        self.assertEqual(paths.count("/server/job_queue/status"), 2)
        self.assertNotIn("/server/webcams/list", paths)

    async def test_queue_recovery_needs_a_fresh_idle_state(self):
        paths = []

        async def busy(req):
            paths.append(req.url.path)
            if req.url.path == "/server/job_queue/status" and paths.count(req.url.path) == 1:
                return httpx.Response(504)
            if req.url.path == "/printer/objects/query" and paths.count(req.url.path) == 2:
                self.objects["print_stats"]["state"] = "printing"
            return await self.handle(req)

        with self.assertRaisesRegex(StartBlocked, "Final printer check"):
            await self.build(busy).start(FILE, SHA)
        self.assertEqual(paths.count("/server/job_queue/status"), 2)
        self.assertNotIn("/printer/print/start", paths)

    async def test_interrupted_middle_block_retries_only_unverified_bytes_on_the_same_ip(self):
        data = bytes(range(251)) * 9300
        unit = 1024 * 1024
        ranges = []
        self.path.write_bytes(data)

        class Cut(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"partial bytes must not count"
                raise httpx.RemoteProtocolError("cut")

        async def capped(req):
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.url.host, "192.168.1.50")
            self.assertEqual(req.url.port, 7125)
            self.assertEqual(req.headers["accept-encoding"], "identity")
            start, end = map(int, req.headers["range"].removeprefix("bytes=").split("-"))
            ranges.append((start, end))
            end = min(end + 1, len(data))
            headers = {"Content-Range": f"bytes {start}-{end - 1}/{len(data)}", "ETag": '"a"'}
            if start >= unit and end - start > unit // 8:
                return httpx.Response(206, headers=headers, stream=Cut())
            return httpx.Response(206, headers=headers, content=data[start:end])

        printer = self.build(capped, url="http://192.168.1.50:7125")
        await printer.verify_file(self.path, FILE)
        self.assertEqual(ranges[:3], [(0, unit - 1), (unit, 2 * unit - 1), (unit, unit + unit // 8 - 1)])
        self.assertEqual(sum(start == 0 for start, _ in ranges), 1)
        self.assertLess(ranges[-1][0], len(data))
        self.assertGreaterEqual(ranges[-1][1], len(data) - 1)

    async def test_bad_ranges_never_authorize_start_even_with_a_matching_body(self):
        n = len(GCODE)
        for bad in (
            {},
            {"Content-Range": f"bytes 1-{n}/{n + 1}"},
            {"Content-Range": f"bytes 0-{n - 1}/*"},
            {"Content-Range": f"bytes 0-{n - 1}/{n + 1}"},
            {"Content-Range": f"bytes 0-{n - 1}/{n}", "Content-Length": str(n + 1)},
            {"Content-Range": f"bytes 0-{n - 1}/{n}", "Content-Encoding": "other"},
        ):

            def invalid(req):
                self.assertEqual(req.method, "GET")
                return httpx.Response(206, content=GCODE, headers=bad)

            with self.subTest(headers=bad), self.assertRaisesRegex(StartBlocked, "verification"):
                await self.build(invalid).start(FILE, SHA)

    async def test_file_changes_between_ranges_block_print_and_full_reply_resets_hash(self):
        n = 1024 * 1024
        data = b"a" * n + b"b"
        self.path.write_bytes(data)
        for mode in ("changed tag", "changed total", "changed bytes", "ignored range"):

            def read(req):
                self.assertEqual(req.method, "GET")
                if req.headers["range"].startswith("bytes=0-"):
                    return httpx.Response(
                        206,
                        content=data[:n],
                        headers={
                            "Content-Range": f"bytes 0-{n - 1}/{n + 1}",
                            "ETag": '"a"',
                        },
                    )
                if mode == "ignored range":
                    return httpx.Response(200, content=data, headers={"ETag": '"a"'})
                size = n + (2 if mode == "changed total" else 1)
                body = b"x" if mode == "changed bytes" else data[n:] + b"b" * (size - n - 1)
                return httpx.Response(
                    206,
                    content=body,
                    headers={
                        "Content-Range": f"bytes {n}-{size - 1}/{size}",
                        "ETag": '"b"' if mode == "changed tag" else '"a"',
                    },
                )

            if mode == "ignored range":
                await self.build(read).verify_file(self.path, FILE)
            else:
                with self.subTest(mode=mode), self.assertRaises(StartBlocked):
                    await self.build(read).start(FILE, hashlib.sha256(data).hexdigest())

    async def test_interrupted_download_restarts_verification_from_zero(self):
        class Broken(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield GCODE[:6]
                raise httpx.RemoteProtocolError("test-key")

        async def drop(req):
            if not self.calls:
                self.calls.append(req)
                return httpx.Response(200, stream=Broken())
            return await self.handle(req)

        for gcode in (GCODE, b"changed"):
            self.calls.clear()
            self.gcode = gcode
            if gcode == GCODE:
                await self.build(drop).start(FILE, SHA)
            else:
                with self.assertRaisesRegex(StartBlocked, "differs"):
                    await self.build(drop).start(FILE, SHA)
            paths = [r.url.path for r in self.calls]
            self.assertEqual(paths.count(f"/server/files/gcodes/{FILE}"), 2)
            self.assertEqual(paths.count("/printer/print/start"), int(gcode == GCODE))

    async def test_start_without_a_reply_recognizes_only_the_matching_active_file(self):
        async def missing(req):
            if req.url.path == "/printer/print/start":
                self.calls.append(req)
                self.objects["print_stats"].update(state="paused", filename=FILE)
                return httpx.Response(status)
            return await self.handle(req)

        for status in (200, 504):
            self.calls.clear()
            self.objects["print_stats"].update(state="standby", filename="")
            self.assertTrue((await self.build(missing).start(FILE, SHA))["started"])
            self.assertEqual(sum(r.url.path == "/printer/print/start" for r in self.calls), 1)

    async def test_persistent_disconnects_are_bounded_and_keep_secrets_private(self):
        def offline(req):
            self.calls.append(req)
            raise httpx.ReadTimeout("test-key http://k1.local:7125")

        printer = self.build(offline)
        with self.assertRaisesRegex(PrinterError, "timed out") as upload:
            await printer.upload(self.path, FILE)
        with self.assertRaisesRegex(StartBlocked, "verification") as verify:
            await printer.start(FILE, SHA)
        for exc in (upload.exception, verify.exception):
            self.assertNotIn("test-key", str(exc))
            self.assertNotIn("k1.local", str(exc))
        self.assertEqual(
            [r.url.path for r in self.calls],
            ["/server/files/upload"] + [f"/server/files/gcodes/{FILE}"] * 2,
        )

    async def test_lost_start_reply_cannot_confirm_another_file_or_an_idle_printer(self):
        async def missing(req):
            if req.url.path == "/printer/print/start":
                self.calls.append(req)
                self.objects["print_stats"].update(after)
                raise httpx.ReadError("test-key")
            return await self.handle(req)

        for after in (dict(filename="other.gcode", state="printing"), dict(filename=FILE, state="standby")):
            self.calls.clear()
            self.objects["print_stats"].update(state="standby", filename="")
            with self.assertRaisesRegex(PrinterError, "Check the printer") as err:
                await self.build(missing).start(FILE, SHA)
            self.assertNotIsInstance(err.exception, StartBlocked)
            self.assertEqual(sum(r.url.path == "/printer/print/start" for r in self.calls), 1)

    async def test_changed_remote_blocked(self):
        self.gcode = b"; Other file\n"
        with self.assertRaisesRegex(PrinterError, "differs"):
            await self.printer.start(FILE, SHA)
        self.assertEqual(len(self.calls), 1)

    async def test_busy_or_incomplete_state_blocks_start(self):
        for key, value in (
            ("print_stats", {"state": "printing"}),
            ("print_stats", {"state": "paused"}),
            ("print_stats", {"state": "error"}),
            ("webhooks", {"state": "shutdown"}),
            ("webhooks", None),
            ("print_stats", {}),
            ("virtual_sdcard", {}),
            ("virtual_sdcard", {"is_active": True}),
            ("pause_resume", {"is_paused": True}),
            ("idle_timeout", {"state": "Printing"}),
        ):
            original, self.objects[key] = self.objects[key], value
            with self.assertRaises(PrinterError, msg=str(value)):
                await self.printer.start(FILE, SHA)
            self.objects[key] = original
        for queue in (
            {},
            {"queued_jobs": [], "queue_state": "starting"},
            {"queued_jobs": [{"filename": "another.gcode"}], "queue_state": "paused"},
        ):
            self.queue = queue
            blocked = await self.printer.status()
            self.assertEqual(blocked["state"], "busy")
            self.assertFalse(blocked["ready"])
            with self.assertRaisesRegex(PrinterError, "queue"):
                await self.printer.start(FILE, SHA)
        self.assertFalse(any(r.url.path.endswith("/start") for r in self.calls))

    async def test_controls_allowlist(self):
        for action, params in (
            ("script", {}),
            ("light", {"on": "1"}),
            ("light", {"on": 1}),
            ("speed", {"percent": True}),
            ("speed", {"percent": 151}),
            ("speed", {"percent": "100\nM0"}),
            ("speed", {"percent": 9}),
        ):
            with self.assertRaises(PrinterError):
                await self.printer.control(action, params)
        self.assertFalse(self.calls)
        with self.assertRaises(PrinterError):
            await self.printer.control("resume")
        await self.printer.control("light", {"on": False})
        self.assertEqual(json.loads(self.calls[-1].content), {"script": "SET_PIN PIN=light_pin VALUE=0"})
        self.objects["print_stats"]["state"] = "printing"
        await self.printer.control("speed", {"percent": 95})
        self.assertEqual(json.loads(self.calls[-1].content), {"script": "M220 S95"})
        for state, action in (("printing", "pause"), ("paused", "resume"), ("paused", "cancel")):
            self.objects["print_stats"]["state"] = state
            await self.printer.control(action)
            self.assertEqual(self.calls[-1].url.path, "/printer/print/" + action)

    async def test_direct_and_web_entries_for_one_printer_share_the_action_lock(self):
        web = self.build(url="http://192.168.1.50")
        direct = self.build(url="http://192.168.1.50:7125")
        async with web._exclusive():
            with self.assertRaisesRegex(PrinterError, "progress"):
                await direct.start(FILE, SHA)
        self.assertEqual(self.calls, [])

    async def test_parallel_start_rejected_and_emergency_stop_bypasses_lock(self):
        entered, unblock = asyncio.Event(), asyncio.Event()

        async def slow(req):
            if req.url.path == f"/server/files/gcodes/{FILE}":
                entered.set()
                await unblock.wait()
            return await self.handle(req)

        pending = asyncio.create_task(self.build(slow).start(FILE, SHA))
        await asyncio.wait_for(entered.wait(), 2)
        with self.assertRaisesRegex(PrinterError, "progress"):
            await self.printer.start(FILE, SHA)
        await self.printer.control("emergency_stop")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0].url.path, "/printer/emergency_stop")
        self.objects["webhooks"]["state"] = "shutdown"
        unblock.set()
        with self.assertRaises(PrinterError):
            await pending

    async def test_camera_discovery_rejects_remote_or_unrelated_paths(self):
        for url in (
            "http://different.host:8080/stream",
            "//different.host/stream",
            "/server/files/config/printer.cfg",
            "/printer/emergency_stop",
        ):
            self.cams = [{"enabled": True, "stream_url": url}]
            with self.assertRaises(PrinterError):
                await self.printer.camera()
        self.assertTrue(all(r.url.path == "/server/webcams/list" for r in self.calls))

    async def test_snapshot_and_explicit_camera(self):
        r = await self.printer.camera(snapshot=True)
        self.assertEqual(self.calls[-1].url, httpx.URL("http://k1.local/webcam/?action=snapshot"))
        self.assertEqual(r.body, JPEG)
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        r = await self.build(camera_url="http://camera.local:8080/live").camera(snapshot=True)
        self.assertEqual(r.body, JPEG)
        self.assertTrue(self.media.closed)
        self.assertEqual(self.calls[-1].url.host, "camera.local")

    async def test_mjpeg_reframes_only_images_and_releases_on_disconnect(self):
        r = await self.printer.camera()
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual(r.headers["X-Accel-Buffering"], "no")
        self.assertIn("multipart/x-mixed-replace", r.headers["Content-Type"])
        for _ in range(2):
            frame = await anext(r.body_iterator)
            self.assertIn(JPEG, frame)
            self.assertIn(b"--forgeframe", frame)
            self.assertNotIn(b"X-Evil", frame)
        await r.body_iterator.aclose()
        self.assertTrue(self.media.closed)

    async def test_no_camera_redirects_or_nonimages(self):
        for status in (200, 302):
            calls = []

            def respond(req):
                calls.append(req)
                return httpx.Response(
                    status,
                    content=b"not a camera",
                    headers={"Content-Type": "text/html", "Location": "http://other.example/"},
                )

            with self.assertRaises(PrinterError):
                await self.build(respond, camera_url="https://camera.local/").camera()
            self.assertEqual(len(calls), 1)

    async def test_camera_fallback_to_still(self):
        async def without_stream(req):
            if "action=stream" in str(req.url):
                return httpx.Response(404)
            return await self.handle(req)

        r = await self.build(without_stream).camera()
        self.assertIn(JPEG, await anext(r.body_iterator))
        self.assertIn("snapshot", str(self.calls[-1].url))
        await r.body_iterator.aclose()


class TestSimulator(unittest.IsolatedAsyncioTestCase):
    """Use the independent ASGI simulator to exercise the full HTTP payloads."""

    async def test_lost_start_confirmation_does_not_repeat_a_print(self):
        from tools.simulator import make_app

        app = make_app(camera=False)
        sim = httpx.ASGITransport(app=app)
        paths = []

        async def lost_reply(request):
            paths.append(request.url.path)
            response = await sim.handle_async_request(request)
            if request.url.path == "/printer/print/start":
                await response.aclose()
                raise httpx.RemoteProtocolError("Printer closed connection")
            return response

        device = Printer(BASE, transport=httpx.MockTransport(lost_reply))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / FILE
            path.write_bytes(GCODE)
            sent = await device.upload(path, FILE)
            result = await device.start(FILE, sent["checksum"])
        self.assertEqual(result, {"started": True, "filename": FILE})
        self.assertEqual(app.state.machine.state, "printing")
        self.assertEqual(paths.count("/server/files/upload"), 1)
        self.assertEqual(paths.count("/printer/print/start"), 1)

    async def test_simulated_print_lifecycle(self):
        from tools.simulator import make_app

        app = make_app(camera=False)
        device = Printer(BASE, transport=httpx.ASGITransport(app=app))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / FILE
            path.write_bytes(b"SET_PRINT_STATS_INFO TOTAL_LAYER=50\n")
            sent = await device.upload(path, FILE)
        self.assertTrue((await device.status())["ready"])
        for attribute in ("queue", "corrupt"):
            setattr(app.state.machine, attribute, True)
            with self.assertRaises(PrinterError):
                await device.start(FILE, sent["checksum"])
            self.assertEqual(app.state.machine.state, "standby")
            setattr(app.state.machine, attribute, False)
        await device.start(FILE, sent["checksum"])
        self.assertEqual((await device.status())["layers"], 50)
        await device.control("pause")
        self.assertEqual((await device.status())["state"], "paused")
        await device.control("speed", {"percent": 80})
        await device.control("light", {"on": False})
        await device.control("resume")
        s = await device.status()
        self.assertEqual(s["speed"], 80)
        self.assertFalse(s["light"])
        self.assertEqual(s["state"], "printing")
        await device.control("cancel")
        self.assertEqual((await device.status())["state"], "cancelled")
        await device.start(FILE, sent["checksum"])
        app.state.machine.last -= 200
        self.assertEqual((await device.status())["state"], "complete")
        await device.control("emergency_stop")
        self.assertEqual((await device.status())["state"], "shutdown")
        history = await device.console()
        self.assertEqual(history[-1]["kind"], "alert")
        self.assertIn("M220 S80", [entry["message"] for entry in history])
        self.assertIn("// Simulated print complete", [entry["message"] for entry in history])


if __name__ == "__main__":
    unittest.main()
