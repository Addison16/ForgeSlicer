"""Spoolman v1 protocol tests. All requests use an in-memory transport."""

import json
import os
import unittest
from unittest.mock import patch

import httpx

from app import spools

SPOOL = {
    "id": 12,
    "filament": {
        "vendor": {"name": "Polymaker"},
        "name": "Midnight",
        "color_hex": "02143CFF",
        "material": " petg ",
        "weight": 1000,
        "price": 22.75,
    },
    "price": 13.75,
    "initial_weight": 500,
    "remaining_weight": 380.2,
    "used_weight": 119.8,
}


class SpoolmanTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"SPOOLMAN_URL": "http://spoolman:7912/workshop/"})
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        original = httpx.AsyncClient

        def handler(request):
            self.calls.append(request)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        def mock(**kw):
            self.assertFalse(kw["trust_env"])
            self.assertFalse(kw["follow_redirects"])
            return original(transport=httpx.MockTransport(handler), **kw)

        transport = patch.object(spools.httpx, "AsyncClient", mock)
        transport.start()
        self.addCleanup(transport.stop)

    async def test_list_is_read_only_and_excludes_archived(self):
        self.answer = httpx.Response(200, json=[SPOOL, {**SPOOL, "id": 99, "archived": True}])
        self.assertTrue(spools.enabled())
        self.assertEqual(
            await spools.list_spools(),
            [
                {
                    "id": 12,
                    "name": "Polymaker Midnight",
                    "color": "#02143c",
                    "material": "PETG",
                    "remaining": 380.2,
                    "price": 27.5,
                }
            ],
        )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0].method, "GET")
        self.assertEqual(
            str(self.calls[0].url), "http://spoolman:7912/workshop/api/v1/spool?allow_archived=false"
        )

    async def test_partial_values_zero_price_and_multicolor(self):
        self.answer = httpx.Response(
            200,
            json=[
                {"id": 1, "filament": {"multi_color_hexes": "#FA5200,9ABDFF"}, "remaining_weight": 0},
                {**SPOOL, "price": None, "remaining_weight": None, "used_weight": 120},
                {
                    "id": 3,
                    "price": 0,
                    "filament": {"material": "PLA", "weight": 750, "color_hex": "invalid"},
                },
                {"id": 4, "filament": {"price": 24}, "used_weight": 40},
            ],
        )
        first, second, third, fourth = await spools.list_spools()
        self.assertEqual(first["remaining"], 0)
        self.assertEqual(first["color"], "#fa5200")
        self.assertIsNone(first["price"])
        self.assertEqual(second["remaining"], 380)
        self.assertEqual(second["price"], 22.75)
        self.assertEqual(third["price"], 0)
        self.assertEqual(third["name"], "PLA")
        self.assertRegex(third["color"], "^#[0-9a-f]{6}$")
        self.assertIsNone(fourth["remaining"])
        self.assertIsNone(fourth["price"])

    async def test_manual_increment_in_grams(self):
        os.environ["SPOOLMAN_URL"] = "https://inventory.example/api/v1/"
        self.answer = httpx.Response(200, json={**SPOOL, "remaining_weight": 369.8})
        self.assertEqual((await spools.use(12, 10.4))["remaining"], 369.8)
        self.assertEqual(len(self.calls), 1)
        request = self.calls[0]
        self.assertEqual(request.method, "PUT")
        self.assertEqual(str(request.url), "https://inventory.example/api/v1/spool/12/use")
        self.assertEqual(json.loads(request.content), {"use_weight": 10.4})

    async def test_bad_inputs_never_reach_inventory(self):
        for sid in (-1, 0, "12", "../other", True, 1.2):
            with self.assertRaises(ValueError):
                await spools.use(sid, 5)
        for g in (-1, 0, None, True, float("nan"), float("inf"), 100001, "10"):
            with self.assertRaises(ValueError):
                await spools.use(12, g)
        for base in ("", "https://name:key@spoolman", "ftp://spoolman", "http://spoolman?key=secret"):
            os.environ["SPOOLMAN_URL"] = base
            self.assertEqual(spools.enabled(), bool(base))
            with self.assertRaises(ValueError):
                await spools.list_spools()
        self.assertEqual(self.calls, [])

    async def test_ambiguous_updates_are_never_retried(self):
        for self.answer in (
            httpx.ReadTimeout("read timed out"),
            httpx.Response(500, text="confidential"),
            httpx.Response(307, headers={"Location": "https://other.example"}),
            httpx.Response(200, json={**SPOOL, "id": 99}),
            httpx.Response(200, text="invalid"),
        ):
            self.calls.clear()
            with self.assertRaisesRegex(ValueError, "Check Spoolman") as exc:
                await spools.use(12, 10)
            self.assertNotIn("confidential", str(exc.exception))
            self.assertEqual(len(self.calls), 1)

    async def test_malformed_inventory(self):
        for self.answer in (
            httpx.Response(200, json={}),
            httpx.Response(200, json=[{}]),
            httpx.Response(403),
            httpx.ConnectError("refused"),
        ):
            with self.assertRaisesRegex(ValueError, "Could not load"):
                await spools.list_spools()
