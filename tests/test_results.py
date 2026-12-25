"""Print results from Moonraker history. Temporary database, simulator only."""

import asyncio
import tempfile
import time
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app import results, store
from app.printer import Printer, PrinterError
from tools.simulator import make_app

FILE = "ForgeSlice-d21ac2-ff78.gcode"
BASE = dict(name="Workshop", machine="k1max", id="main", url="http://k1.local:7125", revision="1")


def entry(key="000001", started=100.0, status="finished", name=FILE, **changes):
    row = dict(id=key, filename=name, status=status, started=started, ended=started + 60)
    return {**row, "seconds": 50, "total_seconds": 60, "filament_mm": 400.0, **changes}


class Results(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folders = {name.upper(): self.data / name for name in ("models", "jobs", "profiles")}
        self.enterContext(patch.multiple(store, DATA=self.data, **folders))
        store.init()
        self.locks = defaultdict(asyncio.Lock)

    def job(self, **changes):
        event = dict(printer="main", filename=FILE, state="started", at=time.time(), **changes)
        return store.put("jobs", dict(state="ready", history=[event]))

    def event(self, job):
        return store.get("jobs", job["id"])["history"][0]

    async def test_result_saved_once_and_reprint_added(self):
        job = self.job()
        other = store.put("jobs", dict(state="ready", history=[dict(state="uploaded")]))
        client = AsyncMock()
        client.history.return_value = [
            entry(status="printing", ended=None),
            entry(name="someone-else.gcode"),
        ]
        await results.sync("main", client, self.locks)
        self.assertEqual([p["status"] for p in self.event(job)["prints"]], ["printing"])
        self.assertTrue(results.expecting(store.records("jobs"), "main"))
        client.history.return_value = [entry("000002", 300.0, "cancelled"), entry()]
        await results.sync("main", client, self.locks)
        prints = self.event(job)["prints"]
        self.assertEqual([p["status"] for p in prints], ["cancelled", "finished"])
        self.assertNotIn("filename", prints[0])
        self.assertFalse(results.expecting(store.records("jobs"), "main"))
        with patch.object(store, "put") as put:
            await results.sync("main", client, self.locks)
            put.assert_not_called()
        self.assertEqual(store.get("jobs", other["id"]), other)

    async def test_unconfirmed_start_is_settled_by_history(self):
        event = dict(state="start unconfirmed", filename=FILE)
        self.assertTrue(results.merge(event, [entry()]))
        self.assertEqual(event["state"], "started")
        upload = dict(state="uploaded", filename=FILE)
        results.merge(upload, [entry()])
        self.assertEqual(upload["state"], "uploaded")

    async def test_saved_prints_are_bounded_and_stable(self):
        event = dict(state="started", filename=FILE)
        rows = [entry(str(n), float(n)) for n in range(1, 40)]
        self.assertTrue(results.merge(event, rows))
        self.assertEqual(len(event["prints"]), results.KEEP)
        self.assertEqual(event["prints"][0]["started"], 39)
        self.assertFalse(results.merge(event, rows))

    async def test_deep_read_pages_and_unused_printer_is_left_alone(self):
        client = AsyncMock()
        await results.sync("main", client, self.locks, deep=True)
        client.history.assert_not_awaited()
        job = self.job()
        filler = [entry(str(n), name="other.gcode") for n in range(results.PAGE)]
        client.history.side_effect = [filler, [entry()]]
        await results.sync("main", client, self.locks, deep=True)
        self.assertEqual([c.args for c in client.history.await_args_list], [(100, 0), (100, 100)])
        self.assertEqual(self.event(job)["prints"][0]["status"], "finished")

    async def test_offline_printer_rereads_older_prints(self):
        self.job()
        client = AsyncMock()
        client.history.side_effect = PrinterError("offline")
        recorder = results.Recorder(self.locks, lambda config: client)
        await recorder._printer(BASE)
        self.assertFalse(recorder.current)
        client.history.side_effect = None
        client.history.return_value = [entry()]
        await recorder._printer(BASE)
        self.assertEqual(recorder.current, {("main", "1")})

    async def test_deleted_job_stays_deleted(self):
        job = self.job()
        client = AsyncMock()

        async def history(*_):
            store.remove("jobs", job["id"])
            return [entry()]

        client.history.side_effect = history
        await results.sync("main", client, self.locks)
        self.assertIsNone(store.get("jobs", job["id"]))

    async def test_moonraker_history_fields(self):
        rows = [
            dict(
                job_id="1", filename=FILE, status=status, start_time=5, end_time=None, print_duration="x"
            )
            for status in ("completed", "cancelled", "in_progress", "klippy_shutdown", "new", None)
        ]
        body = {"result": {"count": 9, "jobs": [*rows, "bad"]}}
        seen = []

        def reply(request):
            seen.append(request)
            return httpx.Response(200, json=body)

        device = Printer(BASE, transport=httpx.MockTransport(reply))
        found = await device.history(100, 200)
        self.assertEqual(
            [r["status"] for r in found],
            ["finished", "cancelled", "printing", "failed", "failed", "failed", "failed"],
        )
        self.assertEqual((found[0]["seconds"], found[0]["ended"], found[-1]["filename"]), (0, None, ""))
        self.assertEqual(seen[0].method, "GET")
        self.assertEqual(dict(seen[0].url.params), {"limit": "100", "start": "200", "order": "desc"})
        body["result"] = {"jobs": None}
        with self.assertRaises(PrinterError):
            await device.history()

    async def test_simulated_prints(self):
        app = make_app(camera=False)
        device = Printer(BASE, transport=httpx.ASGITransport(app=app))
        job = self.job()
        path = self.data / FILE
        path.write_bytes(b"; filament used [mm] = 500.0\n")
        sent = await device.upload(path, FILE)
        await device.start(FILE, sent["checksum"])
        app.state.machine.last -= 60
        await device.control("cancel")
        await device.start(FILE, sent["checksum"])
        app.state.machine.last -= 200
        await results.sync("main", device, self.locks)
        finished, cancelled = self.event(job)["prints"]
        self.assertEqual((finished["status"], cancelled["status"]), ("finished", "cancelled"))
        self.assertAlmostEqual(finished["filament_mm"], 500)
        self.assertAlmostEqual(cancelled["filament_mm"], 250, delta=5)


if __name__ == "__main__":
    unittest.main()
