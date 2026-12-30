"""Exercise real JPEG capture, model payloads and guarded commands without a physical printer."""

import asyncio
import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.responses import Response
from PIL import Image

from app import chatgpt, monitor, store, vision
from app.printer import Printer
from tests.test_monitor import HOOK, ROW
from tools.simulator import make_app

LOCAL = "http://192.168.20.5:11434"
OPTIONS = vision.Options(source="ollama", url=LOCAL, model="local-vl:4b", mode="pause")
FINDING = '{"finding":"spaghetti","confidence":96}'
SAFE = ("clear", 99, b"clear")
CONFIG = monitor._Services(HOOK, "", "", "", ())


class Vision(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        frame = io.BytesIO()
        Image.new("RGB", (1600, 800), "#878787").save(frame, "JPEG", comment=b"camera-secret")
        self.printer = Mock()
        self.printer.camera = AsyncMock(return_value=Response(frame.getvalue(), media_type="image/jpeg"))

    def check_image(self, encoded):
        raw = base64.b64decode(encoded)
        self.assertNotIn(b"camera-secret", raw)
        with Image.open(io.BytesIO(raw)) as photo:
            self.assertEqual(photo.size, (1024, 512))

    async def test_ollama_local_only_and_lm_studio(self):
        def serve(req):
            self.assertNotIn("authorization", req.headers)
            self.assertNotIn("X-Api-Key", req.headers)
            if req.url.path == "/api/tags":
                return httpx.Response(
                    200, json={"models": [{"name": OPTIONS.model}, {"name": "vl:cloud"}]}
                )
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": OPTIONS.model}]})
            body = json.loads(req.content)
            self.assertEqual(body["model"], OPTIONS.model)
            if req.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": ["vision"]})
            msg = body["messages"][0]
            self.assertFalse(body["stream"])
            if req.url.path == "/api/chat":
                self.check_image(msg["images"][0])
                self.assertEqual(body["format"]["properties"]["finding"]["enum"], list(vision.LABELS))
                return httpx.Response(200, json={"done": True, "message": {"content": FINDING}})
            self.assertEqual(req.url.path, "/v1/chat/completions")
            self.check_image(msg["content"][1]["image_url"]["url"].split(",")[1])
            return httpx.Response(
                200, json={"choices": [{"finish_reason": "stop", "message": {"content": FINDING}}]}
            )

        for server in (
            OPTIONS,
            OPTIONS.model_copy(update={"source": "compatible", "url": LOCAL + "/v1"}),
        ):
            transport = httpx.MockTransport(serve)
            self.assertEqual(
                await vision.models(server, transport), [{"id": OPTIONS.model, "label": OPTIONS.model}]
            )
            result = await vision.check(server, self.printer, transport)
            self.assertEqual(result[:2], ("spaghetti", 96))
        self.printer.control.assert_not_called()

    async def test_text_only_remote_and_redirect_rejected_before_sending_image(self):
        for info in (
            {"capabilities": ["completion"]},
            {"capabilities": ["vision"], "remote_host": "cloud"},
            None,
        ):
            calls = []

            def respond(req):
                calls.append(req.url.path)
                if info is None:
                    return httpx.Response(307, headers={"Location": "http://away.example/"})
                return httpx.Response(200, json=info)

            with self.assertRaises(vision.Problem):
                await vision.check(OPTIONS, self.printer, httpx.MockTransport(respond))
            self.assertEqual(calls, ["/api/show"])
        for url in (
            "http://public.example:1234",
            "http://169.254.169.254:1234",
            "8.8.8.8:1234",
            "http://u:p@local:1234",
            "http://ml:1234/private",
            "http://ml:1234?key=test",
        ):
            with self.assertRaises(vision.Problem):
                vision.validate(OPTIONS.model_copy(update={"url": url}), False)
        for name in ("model:cloud", "model:3b-cloud", "cloud/vision"):
            with self.assertRaises(vision.Problem):
                vision.validate(OPTIONS.model_copy(update={"model": name}), False)

    async def test_chatgpt_complete_stream_catalog_and_errors(self):
        options = vision.Options(source="chatgpt", account="test-account", model="test-vision")
        self.enterContext(patch.object(chatgpt, "access", AsyncMock(return_value="session-token")))
        delta = "data: " + json.dumps({"type": "response.output_text.delta", "delta": FINDING}) + "\n\n"
        end = 'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'

        def reply(req):
            self.assertEqual(req.headers["authorization"], "Bearer session-token")
            if req.method == "GET":
                self.assertEqual(str(req.url), chatgpt.RESOURCE + "/models")
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {"slug": "hidden", "visibility": "hide"},
                            {"slug": "text", "visibility": "list", "input_modalities": ["text"]},
                            {"slug": options.model, "visibility": "list", "display_name": "Vision"},
                        ]
                    },
                )
            self.assertEqual(str(req.url), chatgpt.RESOURCE + "/responses")
            data = json.loads(req.content)
            self.assertTrue(data["stream"])
            self.assertIs(data["store"], False)
            self.assertNotIn("tools", data)
            self.assertNotIn("temperature", data)
            self.assertNotIn(options.account, req.content.decode())
            self.check_image(data["input"][0]["content"][1]["image_url"].split(",")[1])
            return httpx.Response(200, text=delta + end)

        self.assertEqual(
            await vision.models(options, httpx.MockTransport(reply)),
            [{"id": options.model, "label": "Vision"}],
        )
        result = await vision.check(options, self.printer, httpx.MockTransport(reply))
        self.assertEqual(result[:2], ("spaghetti", 96))
        for status, data in [
            (200, delta),
            (200, delta + 'data: {"type":"response.failed"}\n' + end),
            (200, "x" * 520000),
            (401, "secret"),
            (429, "secret"),
        ]:
            with self.assertRaises(vision.Blocked if status in (401, 429) else vision.Problem) as err:
                await vision.check(
                    options,
                    self.printer,
                    httpx.MockTransport(lambda req: httpx.Response(status, text=data)),
                )
            self.assertNotIn("secret", str(err.exception))

    def test_strict_classifier_has_no_command_channel(self):
        for bad in (
            '{"finding":"cancel","confidence":100}',
            '{"finding":"blob","confidence":true}',
            '{"finding":"blob","confidence":101}',
            '{"finding":"blob","confidence":97,"action":"pause"}',
            '{"finding":"clear","finding":"blob","confidence":99}',
            "maybe",
            "{}",
            "[]",
        ):
            with self.assertRaises(ValueError):
                vision._result(bad)


class Watcher(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(
            patch.object(store, "DATA", Path(self.enterContext(tempfile.TemporaryDirectory())))
        )
        store.init()
        self.row = store.put("printers", dict(ROW, vision=OPTIONS.model_dump(), vision_version="one"))
        self.state = monitor._Watch(self.row["revision"])
        self.enterContext(patch.object(monitor, "_watches", {"1": self.state}))
        self.device = Mock()
        self.device.status = AsyncMock(
            return_value={"state": "printing", "filename": "private.gcode", "progress": 0.3}
        )
        self.device.control = AsyncMock()
        self.enterContext(patch.object(monitor, "Printer", return_value=self.device))
        self.notices = []

        def channel(req):
            self.assertEqual(req.url.host, "discord.com")
            self.notices.append(json.loads(req.content)["content"])
            return httpx.Response(200)

        self.transport = httpx.MockTransport(channel)

    async def sample(self, *results):
        for result in results:
            self.state.next_check = 0
            with patch.object(vision, "check", AsyncMock(side_effect=[result])):
                await monitor._poll(CONFIG, self.row, self.state, transport=self.transport)

    async def test_end_to_end_moonraker_to_ollama_to_pause_and_discord(self):
        simulator = make_app()
        machine = simulator.state.machine
        machine.name, machine.state = "private.gcode", "printing"
        device = Printer(self.row, transport=httpx.ASGITransport(app=simulator))
        self.enterContext(patch.object(monitor, "Printer", return_value=device))
        sent = []

        def server(req):
            if req.url.host == "discord.com":
                sent.append(json.loads(req.content)["content"])
                return httpx.Response(200)
            if req.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": ["vision"]})
            self.assertEqual(req.url.path, "/api/chat")
            self.assertNotIn(b"private", req.content)
            return httpx.Response(200, json={"done": True, "message": {"content": FINDING}})

        async def tick():
            await monitor._poll(CONFIG, self.row, self.state, transport=httpx.MockTransport(server))

        await tick()
        self.assertEqual(machine.state, "printing")
        self.assertEqual(self.state.candidate, "spaghetti")
        await tick()  # interval has not elapsed
        self.assertEqual(machine.state, "printing")
        machine.advanced += 20
        self.state.next_check = 0
        await tick()
        self.assertEqual(machine.state, "paused")
        await tick()
        self.assertIn("Print paused", monitor.alerts()[0]["message"])
        self.assertEqual(len(sent), 1)
        self.assertIn("Spaghetti", sent[0])
        self.assertNotIn("private", sent[0])
        self.assertNotIn("@", sent[0])

    async def test_builtin_scores_require_fresh_frames_and_pause_only_once(self):
        simulator = make_app()
        machine = simulator.state.machine
        machine.name, machine.state = "workshop.gcode", "printing"
        device = Printer(self.row, transport=httpx.ASGITransport(app=simulator))
        self.enterContext(patch.object(monitor, "Printer", return_value=device))
        options = vision.Options(source="builtin", mode="pause", threshold=95)
        self.row = store.put("printers", dict(self.row, vision=options.model_dump()))

        async def tick(score):
            machine.advanced += 10
            self.state.next_check = 0
            with patch.object(vision.detector, "score", return_value=score) as inference:
                await monitor._poll(CONFIG, self.row, self.state, transport=self.transport)
                inference.assert_called_once()

        for value in (95, 94, 99, None, 98):
            await tick(value)
            self.assertEqual(machine.state, "printing")
        await tick(95)
        self.assertEqual(machine.state, "paused")
        self.assertEqual(sum("Print paused" in text for text in self.notices), 1)
        self.assertIn("Spaghetti score 95/100", self.notices[-1])
        self.assertNotIn(machine.name, self.notices[-1])
        machine.state = "printing"
        await tick(100)
        await tick(100)
        self.assertEqual(machine.state, "printing")

    async def test_confirmations_must_be_fresh_distinct_and_consistent(self):
        hit = ("spaghetti", 95, b"1")
        for middle in (
            SAFE,
            ("uncertain", 99, b"2"),
            ("blob", 99, b"3"),
            hit,
            ("spaghetti", 89, b"2"),
            TimeoutError(HOOK),
        ):
            self.state.clear()
            await self.sample(hit, middle, ("spaghetti", 95, b"4"))
            self.device.control.assert_not_called()
            self.assertFalse(self.state.warned)
            self.assertNotIn(HOOK, str(monitor.alerts()))
        self.state.clear()
        await self.sample(hit)
        self.state.last_sample -= 360
        await self.sample(("spaghetti", 95, b"5"))
        self.device.control.assert_not_called()

    async def test_lost_reply_sends_one_alert_and_never_repeats(self):
        self.device.control.side_effect = TimeoutError(HOOK)
        await self.sample(*[("detached", 99, bytes([k])) for k in range(5)])
        self.device.control.assert_awaited_once()
        self.assertEqual(self.device.control.await_args.args, ("pause",))
        self.assertIn("Pause unconfirmed", self.state.incident)
        self.assertEqual(len(self.notices), 1)
        self.assertNotIn(HOOK, self.notices[0])

    async def test_edited_settings_stale_status_and_same_filename_restart(self):
        await self.sample(("blob", 99, b"1"))
        self.device.status.return_value = dict(self.device.status.return_value, progress=0.01)
        await self.sample(("blob", 99, b"2"))
        self.device.control.assert_not_called()
        await self.sample(("blob", 99, b"3"))
        guard = self.device.control.await_args.kwargs["pause_guard"]
        current = self.device.status.return_value
        self.assertTrue(guard(current))
        for altered in (
            {"progress": 0},
            {"state": "paused"},
            {"filename": "new.gcode"},
            {"controls": False},
        ):
            self.assertFalse(guard(dict(current, **altered)))
        store.put("printers", dict(self.row, vision_version="different"))
        self.assertFalse(guard(current))
        store.remove("printers", "1")
        self.assertFalse(guard(current))

    async def test_warning_only_and_locked_printers(self):
        for mode, controls in (("warn", True), ("pause", False)):
            self.state.clear()
            self.row["vision"]["mode"] = mode
            self.device.status.return_value.update(controls=controls)
            await self.sample(("shift", 99, b"1"), ("shift", 99, b"2"))
            self.assertTrue(self.state.alert)
            self.device.control.assert_not_called()
            if not controls:
                self.assertIn("locked", self.state.incident)

    async def test_no_inference_when_not_printing_or_after_quota_error(self):
        with patch.object(vision, "check", AsyncMock(side_effect=vision.Blocked("limit"))) as detect:
            for state in ("standby", "paused", "offline", "error", "complete"):
                self.device.status.return_value.update(state=state)
                await monitor._poll(CONFIG, self.row, self.state, transport=self.transport)
            detect.assert_not_called()
            self.device.status.return_value.update(state="printing")
            for _ in range(2):
                self.state.next_check = 0
                await monitor._poll(CONFIG, self.row, self.state, transport=self.transport)
            detect.assert_awaited_once()
            self.device.control.assert_not_called()

    async def test_watcher_picks_up_changes_and_cancels_stale_work(self):
        changes, started, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def block(*args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with (
            patch.dict(os.environ, DISCORD_WEBHOOK_URL="", OBICO_ML_URL="", OBICO_FRAME_BASE=""),
            patch.object(monitor, "_poll", block),
        ):
            store.remove("printers", "1")
            run = asyncio.create_task(monitor.run(changes))
            try:
                await asyncio.sleep(0.05)
                self.assertFalse(started.is_set())
                store.put("printers", self.row)
                changes.set()
                await asyncio.wait_for(started.wait(), 2)
                store.remove("printers", "1")
                changes.set()
                await asyncio.wait_for(stopped.wait(), 2)
            finally:
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
