"""Bambu LAN client against a loopback TLS simulator. No printer or Bambu service is contacted."""

import asyncio
import io
import tempfile
import unittest
from ipaddress import IPv4Network
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app import bambu, bambu_video
from app.printer import PrinterError
from tests import rtsp_camera, test_api
from tools.bambu_simulator import CODE, SERIAL, Simulator, certificate


class Rules(unittest.TestCase):
    def test_search_stays_on_private_networks(self):
        hosts = ("forge.example", "8.8.8.8", "127.0.0.1", "192.168.1.50", "192.168.1.9", "10.0.4.2")
        self.assertEqual(
            bambu.networks(*hosts, "172.16.0.1"),
            [IPv4Network("192.168.1.0/24"), IPv4Network("10.0.4.0/24")],
        )

    def test_address_rejects_urls_and_unsafe_hosts(self):
        self.assertEqual(bambu.address(" 192.168.1.60 "), "192.168.1.60")
        for value in ("http://a", "a:80", "a/b", "user@a", "", "169.254.1.1", "0.0.0.0", None):
            with self.subTest(value), self.assertRaises(PrinterError):
                bambu.address(value)

    def test_malformed_certificate(self):
        for value in (b"", b"\x30", b"\x30\x84\xff\xff\xff\xff", bytes(80), b"\x30\x80" * 9):
            self.assertEqual(bambu.common_name(value), "")

    def test_merge_keeps_unreported_values(self):
        old = {"a": {"x": 1, "y": 2}, "b": [1]}
        self.assertEqual(bambu._merge(old, {"a": {"y": 3}, "b": []}), {"a": {"x": 1, "y": 3}, "b": []})

    def test_stream_path_ignores_everything_but_the_path(self):
        default = "/streaming/live/1"
        self.assertEqual(bambu_video.stream_path("rtsps://a:b@other.invalid:1/live/2?x=1"), "/live/2")
        for value in (None, "disable", "", "rtsps://host", "rtsps://host/a b", "rtsp://[x/y"):
            self.assertEqual(bambu_video.stream_path(value), default)


class Session(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.context = certificate(Path(folder))
        other = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.impostor = certificate(Path(other))  # same serial number, different key

    async def device(self, **options):
        self.sim = Simulator(**options)
        mqtt, camera = await self.sim.start(self.context, ports=(0, 0))
        self.addAsyncCleanup(self.sim.stop)
        self.addAsyncCleanup(bambu.disconnect_all)
        self.enterContext(patch.multiple(bambu, MQTT_PORT=mqtt, CAMERA_PORT=camera))
        serial, digest = await bambu.identify("127.0.0.1")
        self.assertEqual(serial, SERIAL)
        self.config = dict(
            id="p", name="P1S", url="127.0.0.1", serial=serial, api_key=CODE, fingerprint=digest
        )
        return bambu.BambuPrinter(self.config)

    async def test_status_shares_one_session_and_merges_changes(self):
        printer = await self.device()
        rows = await asyncio.gather(*(printer.status() for _ in range(5)))
        status = rows[0]
        self.assertEqual(self.sim.logins, [("bblp", CODE)])
        expected = dict(
            online=True, state="printing", ready=False, controls=True, progress=0.42, eta=3900,
            layer=50, layers=120, nozzle=219.8, bed=60, chamber=None, fan=100, light=True, camera=True,
            filename="Simulated part",
        )  # fmt: skip
        self.assertEqual({k: status[k] for k in expected}, expected)
        await self.sim.change(gcode_state="FINISH")
        await asyncio.sleep(0.1)
        status = await printer.status()
        self.assertEqual((status["state"], status["ready"], status["bed"]), ("complete", True, 60))
        await self.sim.change(gcode_state="FAILED", print_error=0x03008014)
        await asyncio.sleep(0.1)
        status = await printer.status()
        self.assertEqual(status["state"], "error")
        self.assertIn("0300-8014", status["message"])

    async def test_h2c_nozzles_chamber_lights_and_camera(self):
        await self.device()
        serial = self.sim.serial = "31B00A000000001"
        self.sim.report["device"] = {
            "ctc": {"info": {"temp": (50 << 16) | 38}},
            "extruder": {"info": [{"id": 0, "temp": 41}, {"id": 1, "temp": (220 << 16) | 219}]},
        }
        self.sim.report["lights_report"] = [
            {"node": "chamber_light", "mode": "on"},
            {"node": "chamber_light2", "mode": "on"},
        ]
        printer = bambu.BambuPrinter({**self.config, "serial": serial})
        status = await printer.status()
        self.assertEqual(bambu.model_name(serial), "Bambu Lab H2C")
        self.assertEqual(status["chamber"], 38)
        self.assertEqual(
            status["nozzles"], dict(left=dict(now=219, target=220), right=dict(now=41, target=0))
        )
        self.assertFalse(status["camera"])
        await printer.control("light", {"on": False})
        nodes = [c["led_node"] for c in self.sim.commands]
        self.assertEqual(nodes, ["chamber_light", "chamber_light2"])
        self.assertFalse((await printer.status())["light"])
        gateway = {**self.config, "serial": serial, "camera_url": "http://gateway/h2c.mjpeg"}
        self.assertTrue((await bambu.BambuPrinter(gateway).status())["camera"])

    async def video(self, code=CODE):
        await self.device()
        serial = self.sim.serial = "31B00A000000001"
        self.sim.report["ipcam"] = {"rtsp_url": "rtsps://192.168.1.60:322/streaming/live/1"}
        source = rtsp_camera.Camera(code)
        server = await asyncio.start_server(source, "127.0.0.1", 0, ssl=self.context)
        self.addCleanup(server.close)
        self.enterContext(patch.object(bambu, "VIDEO_PORT", server.sockets[0].getsockname()[1]))
        return bambu.BambuPrinter({**self.config, "serial": serial}), source

    async def test_rtsp_video_becomes_jpeg(self):
        printer, source = await self.video()
        self.assertTrue((await printer.status())["camera"])
        response = await printer.camera(snapshot=True)
        with Image.open(io.BytesIO(response.body)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (1280, 720)))
            red, green, blue = image.convert("RGB").getpixel((640, 360))
        self.assertTrue(red > 200 and 70 < green < 130 and blue < 90)
        self.assertEqual([m for m, *_ in source.requests][-3:], ["DESCRIBE", "SETUP", "PLAY"])
        for _ in range(50):  # The printer connection must not outlive the viewer.
            if not source.open:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(source.open, 0)

    async def test_rtsp_refusal_hides_the_code(self):
        printer, source = await self.video(code="different")
        with self.assertRaises(PrinterError) as caught:
            await printer.camera(snapshot=True)
        self.assertNotIn(CODE, str(caught.exception))
        self.assertIn(("DESCRIBE", True), [(method, signed) for method, _, signed in source.requests])
        self.assertNotIn("PLAY", [method for method, *_ in source.requests])

    async def test_rtsp_certificate_is_pinned(self):
        printer, source = await self.video()
        server = await asyncio.start_server(source, "127.0.0.1", 0, ssl=self.impostor)
        self.addCleanup(server.close)
        with (
            patch.object(bambu, "VIDEO_PORT", server.sockets[0].getsockname()[1]),
            self.assertRaisesRegex(PrinterError, "identity"),
        ):
            await printer.camera(snapshot=True)
        self.assertEqual(source.requests, [])

    async def test_a1(self):
        await self.device()
        serial = self.sim.serial = "03900A000000001"
        del self.sim.report["chamber_temper"]
        status = await bambu.BambuPrinter({**self.config, "serial": serial}).status()
        self.assertEqual(bambu.model_name(serial), "Bambu Lab A1")
        self.assertEqual((status["camera"], status["nozzles"], status["chamber"]), (True, None, None))

    async def test_camera_certificate_is_pinned(self):
        await self.device()
        seen = []

        async def capture(reader, writer):
            seen.append(await reader.read(80))
            writer.close()

        server = await asyncio.start_server(capture, "127.0.0.1", 0, ssl=self.impostor)
        self.addCleanup(server.close)
        with patch.object(bambu, "CAMERA_PORT", server.sockets[0].getsockname()[1]):
            with self.assertRaisesRegex(PrinterError, "identity"):
                await bambu.BambuPrinter(self.config).camera(snapshot=True)
            await asyncio.sleep(0.1)
            self.assertEqual(seen, [b""])
            # A separate camera certificate works once the operator has pinned it.
            pin = await bambu.camera_identity("127.0.0.1", SERIAL)
            with self.assertRaisesRegex(PrinterError, "unavailable"):
                await bambu.BambuPrinter({**self.config, "camera_fingerprint": pin}).camera(
                    snapshot=True
                )
            self.assertEqual(len(seen[-1]), 80)

    async def test_controls(self):
        printer = await self.device()
        await printer.control("light", {"on": False})
        await printer.control("speed", {"level": 3})
        await printer.control("pause")
        with self.assertRaisesRegex(PrinterError, "unavailable"):
            await printer.control("pause")
        await printer.control("resume")
        await printer.control("cancel")
        names = [c["command"] for c in self.sim.commands]
        self.assertEqual(names, ["ledctrl", "print_speed", "pause", "resume", "stop"])
        self.assertEqual((await printer.status())["state"], "cancelled")
        for action, params in (
            ("speed", {"level": 9}),
            ("speed", {"percent": 90}),
            ("emergency_stop", {}),
        ):
            with self.assertRaises(PrinterError):
                await printer.control(action, params)
        self.assertEqual(len(self.sim.commands), 5)

    async def test_guarded_monitor_pause_uses_current_job_and_fresh_report(self):
        printer = await self.device()
        before = await printer.status()

        def guard(status):
            return status["filename"] == before["filename"]

        with self.assertRaises(PrinterError):
            await printer.control("pause", pause_guard=lambda status: False)
        link = bambu._link(self.config)
        link.report_time -= 60
        with self.assertRaises(PrinterError):
            await printer.control("pause", pause_guard=guard)
        self.assertFalse(self.sim.commands)
        await self.sim.change(mc_percent=43)
        await asyncio.sleep(0.1)
        await printer.control("pause", pause_guard=guard)
        self.assertEqual((await printer.status())["state"], "paused")
        self.assertEqual([c["command"] for c in self.sim.commands], ["pause"])

    async def test_without_developer_mode(self):
        printer = await self.device(locked=True)
        status = await printer.status()
        self.assertEqual((status["online"], status["controls"]), (True, False))
        self.assertIn("Developer Mode", status["message"])
        with self.assertRaisesRegex(PrinterError, "Developer Mode"):
            await printer.control("pause")
        self.assertEqual(self.sim.commands, [])
        # Some firmware only reveals the restriction in its reply.
        with (
            patch.object(bambu, "locked", return_value=False),
            self.assertRaisesRegex(PrinterError, "Developer Mode"),
        ):
            await printer.control("pause")

    async def test_unconfirmed_command_is_sent_once(self):
        printer = await self.device(silent=True)
        await printer.status()
        real = asyncio.timeout
        with (
            patch.object(bambu.asyncio, "timeout", lambda s: real(min(s, 0.3))),
            self.assertRaisesRegex(PrinterError, "not confirmed"),
        ):
            await printer.control("pause")
        self.assertEqual(len(self.sim.commands), 1)

    async def test_rejected_code_is_not_retried(self):
        await self.device()
        printer = bambu.BambuPrinter({**self.config, "api_key": "wrong123"})
        for _ in range(3):
            self.assertIn("Access code", (await printer.status())["message"])
        self.assertEqual(len(self.sim.logins), 1)

    async def test_changed_identity_never_receives_the_code(self):
        await self.device()
        printer = bambu.BambuPrinter({**self.config, "fingerprint": "0" * 64})
        status = await printer.status()
        self.assertFalse(status["online"])
        self.assertIn("different device", status["message"])
        self.assertEqual(self.sim.logins, [])

    async def test_camera(self):
        printer = await self.device()
        response = await printer.camera(snapshot=True)
        self.assertEqual(response.media_type, "image/jpeg")
        self.assertTrue(response.body.startswith(b"\xff\xd8"))

    async def test_discovery(self):
        await self.device()
        # The port probe ends before TLS starts, which asyncio's test server logs.
        asyncio.get_running_loop().set_exception_handler(lambda *_: None)
        rows = await bambu.discover(["127.0.0.1", "127.0.0.2"])
        self.assertEqual(rows, [dict(host="127.0.0.1", serial=SERIAL, model="Bambu Lab P1S")])


class Http(unittest.TestCase):
    """Reuse the isolated server setup without inheriting its whole suite."""

    key = test_api.Api.key
    client = staticmethod(test_api.Api.client)
    connected, ok, printer = test_api.Api.connected, test_api.Api.ok, test_api.Api.printer

    def setUp(self):
        test_api.Api.setUp(self)
        self.identity = self.enterContext(
            patch.object(bambu, "identify", return_value=(SERIAL, "a" * 64))
        )
        self.camera = self.enterContext(patch.object(bambu, "camera_identity", return_value="c" * 64))
        self.verify = self.enterContext(patch.object(bambu.BambuPrinter, "verify", return_value=None))
        self.route = "/api/printers/bambu"
        self.body = dict(name="P1S", host="192.168.1.60", code=CODE, serial=SERIAL)

    def test_add_edit_and_remove(self):
        c = self.connected()
        self.assertEqual(self.client().post(self.route, json=self.body).status_code, 401)
        saved = self.ok(c.post(self.route, json=self.body))
        self.assertEqual((saved["model"], saved["machine"]), ("Bambu Lab P1S", "bambu"))
        for text in (str(saved), c.get("/api/state").text):
            self.assertNotIn(CODE, text)
            self.assertNotIn("a" * 64, text)
            self.assertNotIn("c" * 64, text)
        self.assertIn("already added", c.post(self.route, json=self.body).text)
        found = self.ok(c.post(self.route + "/find", json={"host": "192.168.1.60"}))
        self.assertEqual(found["printers"][0]["saved"], saved["id"])

        edit = {**self.body, "id": saved["id"], "code": "", "host": "192.168.1.61"}
        moved = self.ok(c.post(self.route, json=edit))
        self.assertEqual(moved["url"], "192.168.1.61")
        self.assertNotEqual(moved["revision"], saved["revision"])
        self.camera.assert_awaited_once()  # not pinned again without a code
        self.identity.return_value = (SERIAL, "b" * 64)
        self.assertIn("Enter the access code", c.post(self.route, json=edit).text)
        self.identity.return_value = ("01P00A000000002", "b" * 64)
        self.assertIn("different printer", c.post(self.route, json=edit).text)

        key = saved["id"]
        code = dict(revision=moved["revision"], before="x", after="y")
        self.assertEqual(c.put(f"/api/printers/{key}/gcode", json=code).status_code, 400)
        k1 = dict(id=key, name="K1", machine="k1max", url="http://printer.invalid")
        self.assertEqual(c.post("/api/printers", json=k1).status_code, 400)
        self.ok(c.delete("/api/printers/" + key))
        self.assertEqual(self.ok(c.get("/api/state"))["printers"], [])

    def test_failures_save_nothing_and_hide_the_code(self):
        c = self.connected()
        self.verify.side_effect = PrinterError("Access code not accepted.")
        self.assertEqual(c.post(self.route, json=self.body).status_code, 400)
        long = c.post(self.route, json={**self.body, "code": "secret" * 9})
        self.assertEqual(long.status_code, 422)
        self.assertNotIn("secret", long.text)
        self.assertEqual(self.ok(c.get("/api/state"))["printers"], [])

    def test_search_uses_saved_printer_network(self):
        c = self.connected()
        self.printer(c, url="http://192.168.7.20:7125")
        with patch.object(bambu, "discover", return_value=[]) as search:
            result = self.ok(c.post(self.route + "/find", json={}))
        self.assertEqual(result, {"networks": ["192.168.7.0/24"], "printers": []})
        self.assertEqual(len(search.call_args[0][0]), 254)


if __name__ == "__main__":
    unittest.main()
