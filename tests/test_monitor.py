"""Monitoring stays offline in this suite. All remote services are mock transports."""

import asyncio
import json
import logging
import os
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import FastAPI
from fastapi.responses import Response

from app import monitor

HOOK = "https://discord.com/api/webhooks/123456789012345678/EXAMPLE_ONLY_OFFLINE_TOKEN"
ML = "http://192.168.1.2:3333"
FRAMES = "http://172.18.0.4:8486"
ROW = {
    "id": "1",
    "revision": "a",
    "name": "Shop @everyone <@123> **https://example.com**",
    "url": "http://printer.local:7125",
    "api_key": "private-print-credential",
}
JPEG = b"\xff\xd8\xff\xe0fake\xff\xd9"
LOUD = {"detections": [["failure", 0.9, [100, 100, 10, 10]]] * 12}
CONFIG = monitor._Services(HOOK, ML, FRAMES, "private-obico-token", ())


def event(state, filename="private-model.gcode"):
    return {"state": state, "filename": filename}


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    key: ""
                    for key in (
                        "DISCORD_WEBHOOK_URL",
                        "OBICO_ML_URL",
                        "OBICO_FRAME_BASE",
                        "OBICO_ML_TOKEN",
                    )
                },
            )
        )
        self.enterContext(patch.object(monitor, "_watches", {}))
        self.enterContext(patch.object(monitor, "_frames", {}))
        self.device = Mock()
        self.device.status = AsyncMock(return_value=event("printing"))
        self.device.camera = AsyncMock(return_value=Response(JPEG, media_type="image/jpeg"))
        self.printer = self.enterContext(patch.object(monitor, "Printer", return_value=self.device))
        self.state = monitor._Watch(ROW["revision"])
        monitor._watches["1"] = self.state
        self.app = FastAPI()
        self.app.include_router(monitor.router)

    async def test_default_is_inert(self):
        with patch.object(monitor.store, "records") as records:
            await asyncio.wait_for(monitor.run(), 0.5)
            records.assert_not_called()
        self.assertEqual(monitor.settings(), {"discord": False, "obico": False, "issues": []})
        self.assertFalse(monitor.latest("unknown")["alert"])
        self.printer.assert_not_called()

    async def test_origin_validation_and_secret_redaction(self):
        for url in (
            "http://discord.com/api/webhooks/123456/invalid",
            HOOK + "?leak=1",
            HOOK.replace("discord.com", "discord.com.other.test"),
            HOOK.replace("discord.com", "user@discord.com"),
            HOOK + "/redirect",
        ):
            with patch.dict(os.environ, DISCORD_WEBHOOK_URL=url):
                s = monitor.settings()
                self.assertFalse(s["discord"])
                self.assertTrue(s["issues"])
                self.assertNotIn(url, repr(s))
        for base in (
            "https://remote.example:3333",
            "http://169.254.169.254:8333",
            "http://8.8.8.8:3333",
            "http://ml:3333/path",
            "http://token@ml:3333",
        ):
            with patch.dict(os.environ, OBICO_ML_URL=base, OBICO_FRAME_BASE=FRAMES):
                self.assertFalse(monitor.settings()["obico"])
        with patch.dict(
            os.environ,
            OBICO_ML_URL="http://obico:3333",
            OBICO_FRAME_BASE="http://forgeslice:8486",
            DISCORD_WEBHOOK_URL=HOOK,
            OBICO_ML_TOKEN="private-obico-token",
        ):
            self.assertEqual(monitor.settings(), {"discord": True, "obico": True, "issues": []})
        addresses = [("unused", 0, 0, 0, ("172.18.0.8", 3333))]
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(return_value=addresses)):
            self.assertEqual(
                await monitor._private_address("http://obico:3333"), "http://172.18.0.8:3333"
            )
            addresses.append(("unused", 0, 0, 0, ("8.8.8.8", 3333)))
            with self.assertRaises(ValueError):
                await monitor._private_address("http://obico:3333")

    async def test_discord_observed_transitions_only(self):
        sent = []

        async def capture(req):
            sent.append(req)
            return httpx.Response(200)

        events = [
            "complete",
            "standby",
            "printing",
            "printing",
            "paused",
            "printing",
            "offline",
            "busy",
            "printing",
            "complete",
            "complete",
            "printing",
            "cancelled",
            "printing",
            "error",
            "shutdown",
        ]
        config = monitor._Services(HOOK, "", "", "", ())
        for state in events:
            self.device.status.return_value = event(state)
            await monitor._poll(config, ROW, self.state, transport=httpx.MockTransport(capture))
        self.device.camera.assert_not_called()
        expected = ["printing", "paused", "complete", "printing", "cancelled", "printing", "error"]
        self.assertEqual(len(sent), len(expected))
        for req, kind in zip(sent, expected):
            self.assertEqual(req.method, "POST")
            self.assertEqual(str(req.url), HOOK + "?wait=true")
            body = json.loads(req.content)
            self.assertEqual(body["allowed_mentions"], {"parse": []})
            self.assertIn(monitor._LABELS[kind], body["content"])
            for private in ("@", "https://", "private-model", "credential", "printer.local"):
                self.assertNotIn(private, body["content"])

    async def test_webhook_failure_never_redirects_or_retries(self):
        for code in (302, 429, 500):
            attempts = []

            def fail(req):
                attempts.append(req)
                return httpx.Response(code, headers={"Location": "https://unknown.example/"}, text=HOOK)

            await monitor._notify(CONFIG, ROW["name"], "error", self.state, httpx.MockTransport(fail))
            self.assertEqual(len(attempts), 1)
            self.assertTrue(monitor.latest("1")["delivery_error"])
            self.assertNotIn(HOOK, repr(monitor.latest("1")))

    async def test_obico_callback_is_scoped_and_single_use(self):
        async def infer(req):
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.url.path, "/p/")
            self.assertEqual(req.headers["Authorization"], "Bearer private-obico-token")
            self.assertNotIn("X-Api-Key", req.headers)
            callback = req.url.params["img"]
            self.assertTrue(callback.startswith(FRAMES + "/_monitor/"))
            self.assertNotIn("printer.local", callback)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app)) as client:
                snapshot = await client.get(callback)
                self.assertEqual(snapshot.content, JPEG)
                self.assertEqual(snapshot.headers["Content-Type"], "image/jpeg")
                self.assertIn("no-store", snapshot.headers["Cache-Control"])
                self.assertEqual((await client.get(callback)).status_code, 404)
            return httpx.Response(200, json=LOUD)

        score = await monitor._predict(CONFIG, self.device, httpx.MockTransport(infer))
        self.assertAlmostEqual(score, 10.8)
        self.assertFalse(monitor._frames)
        self.device.camera.assert_awaited_once_with(snapshot=True)
        monitor._frames["expired"] = (time.monotonic() - 1, JPEG)
        self.assertEqual((await monitor.consume_frame("expired")).status_code, 404)
        self.assertFalse(monitor._frames)

    async def test_inference_cannot_skip_frame_or_leak_data(self):
        for code in (200, 302, 503):

            def ignored(req):
                return httpx.Response(code, json=LOUD, headers={"Location": "https://outside.example/"})

            with self.assertRaises(ValueError):
                await monitor._predict(CONFIG, self.device, httpx.MockTransport(ignored))
            self.assertFalse(monitor._frames)
        for data in (
            b"{}",
            b"bad",
            b'{"detections": [1]}',
            b'{"detections":[["failure",NaN,[1,2,3,4]]]}',
        ):
            with self.assertRaises(ValueError):
                monitor._score(data)
        self.assertEqual(monitor._score(b'{"detections":[]}'), 0)

    async def test_sustained_scores_and_only_one_notification(self):
        self.state.stage = "printing"
        self.state.filename = event("printing")["filename"]
        with (
            patch.object(monitor, "_notify", AsyncMock()) as notify,
            patch.object(monitor, "_predict", AsyncMock(return_value=10.8)) as detect,
        ):

            def move_clock(seconds):
                # Advance the watch without altering asyncio's clock.
                if self.state.high_since is not None:
                    self.state.high_since -= seconds

            for _ in range(6):
                await monitor._poll(CONFIG, ROW, self.state)
                move_clock(10)
                self.assertFalse(monitor.latest("1")["alert"])
            for _ in range(4):
                await monitor._poll(CONFIG, ROW, self.state)
                self.assertTrue(monitor.latest("1")["alert"])
            notify.assert_awaited_once()
            self.assertEqual(notify.await_args.args[2], "alert")
            self.device.control.assert_not_called()
            self.device.status.return_value = event("paused")
            await monitor._poll(CONFIG, ROW, self.state)
            self.assertEqual(detect.await_count, 10)
            self.device.status.return_value = event("complete")
            await monitor._poll(CONFIG, ROW, self.state)
            self.assertFalse(monitor.latest("1")["alert"])
            self.assertIsNone(monitor.latest("1")["score"])

    async def test_failure_interrupts_trend_and_never_leaks(self):
        self.state.stage, self.state.filename = "printing", event("printing")["filename"]
        self.state.streak, self.state.high_since = 6, time.monotonic() - 61
        with patch.object(monitor, "_predict", AsyncMock(side_effect=ValueError(HOOK))):
            await monitor._poll(CONFIG, ROW, self.state)
        public = monitor.latest("1")
        self.assertTrue(public["message"])
        self.assertNotIn(HOOK, repr(public))
        self.assertFalse(public["alert"])
        self.assertEqual(self.state.streak, 0)
        self.assertIsNone(self.state.high_since)
        guard = monitor._PrivateLogs()
        for message in (
            HOOK,
            FRAMES + "/_monitor/example",
            "GET /p/?img=https%3A%2F%2Fsvc%2F_monitor%2Ftoken",
        ):
            self.assertFalse(guard.filter(logging.makeLogRecord({"msg": message})))

    async def test_cancel_background_task(self):
        started = asyncio.Event()

        async def hold(*args):
            started.set()
            await asyncio.Event().wait()

        with (
            patch.dict(os.environ, DISCORD_WEBHOOK_URL=HOOK),
            patch.object(monitor.store, "records", return_value=[ROW]),
            patch.object(monitor, "_poll", hold),
        ):
            task = asyncio.create_task(monitor.run())
            try:
                await asyncio.wait_for(started.wait(), 2)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertFalse(monitor._frames)
            self.assertFalse(monitor._watches)


if __name__ == "__main__":
    unittest.main()
