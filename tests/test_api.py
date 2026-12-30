"""HTTP and SQLite integration checks, isolated from operator files and hardware.

Run with ORCA_BIN pointing at an unpacked OrcaSlicer AppRun to exercise the
real subprocess worker. No test contacts a model service or physical printer.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import os
import struct
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

from fastapi.responses import Response
from fastapi.testclient import TestClient

from app import __version__, orca, store

# Importing the server configures its file creation mask. Avoid leaking that
# process-wide change to the rest of the test suite.
_mask = os.umask(0o077)
try:
    from app import main
finally:
    os.umask(_mask)


class Api(unittest.TestCase):
    key = "private-integration-test-key"

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.data = Path(folder).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "FORGESLICE_DATA": str(self.data),
                    "FORGESLICE_PASSWORD": self.key,
                },
            )
        )
        # Both modules bind directory constants at import time. Patch them even
        # when another test imported the server first, before starting the API.
        for module in (main, store):
            self.enterContext(
                patch.multiple(
                    module,
                    DATA=self.data,
                    MODELS=self.data / "models",
                    JOBS=self.data / "jobs",
                    PROFILES=self.data / "profiles",
                )
            )
        self.enterContext(patch.object(main, "attempts", main.defaultdict(main.deque)))
        self.printers = self.enterContext(patch.object(main, "Printer", autospec=True))
        self.device = self.printers.return_value
        self.device.status.return_value = {"ready": True, "state": "standby"}
        self.device.control.return_value = {"ok": True}
        self.device.upload.return_value = {"checksum": "a" * 64}
        self.device.start.return_value = {"ok": True}

    @staticmethod
    def client():
        return TestClient(
            main.app,
            base_url="https://forge.test",
            headers={"x-forgeslice": "1", "Origin": "https://forge.test"},
        )

    def connected(self):
        client = self.enterContext(self.client())
        self.ok(client.post("/api/login", json={"password": self.key}))
        return client

    def ok(self, response):
        self.assertEqual(response.status_code, 200, response.text[:500])
        return response.json()

    def sample(self, client):
        return self.ok(client.post("/api/import", json={"provider": "sample", "model_id": "axis"}))

    def printer(self, client, **changes):
        payload = dict(machine="k1max", name="Test K1 Max", url="http://printer.invalid:7125")
        return self.ok(client.post("/api/printers", json={**payload, **changes}))

    def test_manyfold_library_private_and_scoped(self):
        self.enterContext(
            patch.dict(os.environ, {"MANYFOLD_URL": "http://one", "MANYFOLD_TOKEN": "private-key"})
        )
        client = self.connected()
        guest = self.client()
        listing = "/api/manyfold/models"
        cover = "/api/manyfold/cover/key"
        for path in (listing, cover):
            self.assertEqual(guest.get(path).status_code, 401)
        data = {"member": [{"name": "Box", "@id": "/models/key"}], "totalItems": 1}
        upstream = self.enterContext(patch.object(main.sources, "_json", return_value=data))
        self.assertEqual(client.get(listing + "?page=0").status_code, 400)
        page = self.ok(client.get(listing))
        self.assertNotIn("private-key", json.dumps(page))
        scope = page["scope"]
        self.assertTrue(scope)
        self.assertEqual(page["items"][0]["url"], "http://one/models/key")
        self.ok(
            client.post("/api/connections/manyfold/save", json={"url": "http://other", "auth": "public"})
        )
        old = dict(provider="manyfold", model_id="key", scope=scope)
        self.assertEqual(client.get(listing, params=dict(page=2, scope=scope)).status_code, 409)
        self.assertEqual(client.get(cover, params=dict(scope=scope)).status_code, 204)
        self.assertEqual(client.get("/api/detail", params=old).status_code, 409)
        self.assertEqual(client.post("/api/import", json=old).status_code, 409)
        self.assertEqual(upstream.await_count, 1)
        new = self.ok(client.get(listing))
        self.assertNotEqual(new["scope"], scope)
        self.assertEqual(new["items"][0]["url"], "http://other/models/key")
        self.assertNotIn("Authorization", upstream.await_args.kwargs["headers"])

    def wait_library(self, client):
        for _ in range(150):
            result = self.ok(client.get("/api/manyfold/library"))
            if not result["scanning"]:
                return result
            time.sleep(0.02)
        self.fail("The library scan did not finish.")

    def test_manyfold_cache_restart_refresh_and_separation(self):
        self.enterContext(
            patch.dict(os.environ, {"MANYFOLD_URL": "http://one", "MANYFOLD_TOKEN": "private-key"})
        )
        path = "/api/manyfold/library"

        def listing(name):
            return dict(
                member=[
                    {
                        "name": name,
                        "@id": "/models/" + name,
                        "caption": "long description",
                        "creator": {"name": "Maker"},
                    }
                ],
                totalItems=1,
            )

        upstream = self.enterContext(patch.object(main.sources, "_json", return_value=listing("Box")))
        with self.client() as client:
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.post(path + "/rescan?scope=x").status_code, 401)
            self.ok(client.post("/api/login", json={"password": self.key}))
            first = self.wait_library(client)
            self.assertEqual(first["items"], [dict(id="Box", title="Box", creator="Maker")])
            self.assertEqual(upstream.await_count, 1)
            record = store.get("catalogs", "manyfold")
            self.assertTrue(record["fetched"])
            self.assertNotIn("private-key", json.dumps(record))
            self.assertNotIn("long description", json.dumps(record))
            self.assertNotIn(record["identity"], json.dumps(first))

        with patch.object(main.connections, "_scope_key", os.urandom(32)), self.client() as client:
            self.ok(client.post("/api/login", json={"password": self.key}))
            restored = self.ok(client.get(path))
            self.assertNotEqual(restored["scope"], first["scope"])
            self.assertEqual(restored["items"], first["items"])
            self.assertFalse(restored["scanning"])
            self.assertEqual(upstream.await_count, 1)
            cursor = dict(revision=restored["revision"], offset=1, scope=restored["scope"])
            self.assertEqual(self.ok(client.get(path, params=cursor))["items"], [])
            upstream.return_value = dict(member=[], totalItems=8)
            self.ok(client.post(path + "/rescan", params=cursor))
            failed = self.wait_library(client)
            self.assertIn("incomplete", failed["error"])
            self.assertEqual(failed["items"], first["items"])
            self.assertEqual(store.get("catalogs", "manyfold"), record)
            self.assertEqual(upstream.await_count, 2)

        # Simulate an old index at startup. No library request should be needed.
        store.put("catalogs", dict(record, fetched=time.time() - 6 * 3600 - 1))
        upstream.return_value = listing("New")
        with self.client() as client:
            self.ok(client.post("/api/login", json={"password": self.key}))
            for _ in range(100):
                if store.get("catalogs", "manyfold")["items"][0]["title"] == "New":
                    break
                time.sleep(0.02)
            self.assertEqual(upstream.await_count, 3)
            new = self.ok(client.get(path))
            self.assertEqual([row["title"] for row in new["items"]], ["New"])
            self.assertNotIn("Box", json.dumps(new))
            self.ok(
                client.post(
                    "/api/connections/manyfold/save",
                    json={"url": "http://one", "auth": "token", "token": "other-account"},
                )
            )
            self.assertIsNone(store.get("catalogs", "manyfold"))
            self.assertEqual(client.get(path, params={"scope": new["scope"]}).status_code, 409)
            upstream.return_value = listing("Other")
            self.assertEqual(self.wait_library(client)["items"][0]["id"], "Other")
            self.ok(client.post("/api/connections/manyfold/reset", json={}))
            self.assertIsNone(store.get("catalogs", "manyfold"))

    def test_manyfold_one_scan_for_multiple_clients(self):
        self.enterContext(patch.dict(os.environ, {"MANYFOLD_URL": "http://one"}))
        client = self.connected()
        path = "/api/manyfold/library"

        hold = True

        async def page(number, scope):
            while hold:
                await asyncio.sleep(0.01)
            return dict(items=[dict(id="m", title="M", creator="")], total=1, more=False)

        upstream = self.enterContext(patch.object(main.sources, "manyfold_page", side_effect=page))
        start = self.ok(client.get(path))
        self.assertTrue(start["scanning"])
        for _ in range(2):
            self.assertTrue(
                self.ok(client.post(path + "/rescan", params={"scope": start["scope"]}))["scanning"]
            )
        hold = False
        self.assertEqual(self.wait_library(client)["items"][0]["title"], "M")
        self.assertEqual(upstream.await_count, 1)

        hold = True
        with patch.dict(os.environ, {"MANYFOLD_TOKEN": "changed"}):
            switched = self.ok(client.get(path))
            self.assertFalse(switched["items"])
            self.assertNotEqual(switched["scope"], start["scope"])
            self.assertIsNone(store.get("catalogs", "manyfold"))

    def test_manyfold_change_test_reset_and_redaction(self):
        route = "/api/connections/manyfold/"
        self.enterContext(
            patch.dict(os.environ, {"MANYFOLD_URL": "http://old", "MANYFOLD_TOKEN": "docker-key"})
        )
        c = self.connected()
        anon = self.client()
        self.assertEqual(anon.post(route + "reset", json={}).status_code, 401)

        def settings():
            state = self.ok(c.get("/api/state"))
            for secret in ("hidden-id", "hidden-secret", "temporary", "docker-key"):
                self.assertNotIn(secret, json.dumps(state))
            return state["connections"]["manyfold"]

        self.assertEqual(settings()["url"], "http://old")
        config = dict(
            auth="oauth", url="manyfold:3214/api/", client_id="hidden-id", client_secret="hidden-secret"
        )
        model = {"@id": "/models/axis", "name": "Axis"}
        calls = []

        async def upstream(client, url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/oauth/token"):
                self.assertEqual(
                    kwargs["data"],
                    dict(
                        client_id="hidden-id",
                        client_secret="hidden-secret",
                        grant_type="client_credentials",
                        scope="read",
                    ),
                )
                return {"access_token": "temporary"}
            return {"member": [model]}

        self.enterContext(patch.object(main.sources, "_json", side_effect=upstream))
        self.assertEqual(self.ok(c.post(route + "test", json=config)), {"ok": True})
        self.assertEqual(settings()["url"], "http://old")
        self.assertEqual(calls[-1][0], "http://manyfold:3214/models")
        self.assertEqual(calls[-1][1]["headers"]["Authorization"], "Bearer temporary")
        response = self.ok(c.post(route + "save", json=config))
        self.assertNotIn("hidden", json.dumps(response))
        self.assertEqual(
            settings(), dict(auth="oauth", url="http://manyfold:3214", saved=True, docker=True)
        )
        result = self.ok(c.get("/api/search?provider=manyfold&q=Axis"))
        self.assertEqual(result[0]["url"], "http://manyfold:3214/models/axis")
        self.assertEqual(calls[-1][1]["headers"]["Authorization"], "Bearer temporary")
        self.ok(c.post(route + "test", json=dict(auth="keep", url="http://manyfold:3214")))
        count = len(calls)
        for change in (
            dict(auth="keep", url="https://new"),
            dict(auth="public", url="http://name:hidden@other"),
            dict(auth="public", url="ftp://host"),
            dict(auth="token", url="https://other", token="hidden\nbad"),
            dict(auth="public", url="http://host?token=hidden"),
        ):
            response = c.post(route + "test", json=change)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("hidden", response.text)
        self.assertEqual(count, len(calls))
        self.ok(c.post(route + "save", json=dict(auth="public", url="https://new/models/")))
        self.ok(c.get("/api/search?provider=manyfold&q=Axis"))
        self.assertEqual(calls[-1][0], "https://new/models")
        self.assertNotIn("Authorization", calls[-1][1]["headers"])
        self.ok(c.post(route + "reset", json={}))
        self.assertFalse(settings()["saved"])
        self.ok(c.get("/api/search?provider=manyfold&q=Axis"))
        self.assertEqual(calls[-1][0], "http://old/models")
        self.assertEqual(calls[-1][1]["headers"]["Authorization"], "Bearer docker-key")

    def test_thingiverse_connection(self):
        c = self.connected()
        path = "/api/connections/thingiverse/"
        with (
            patch.dict(os.environ, {"THINGIVERSE_TOKEN": ""}),
            patch.object(main.sources, "_json", return_value={"hits": []}) as upstream,
        ):
            config = dict(auth="token", token="private-key")
            self.ok(c.post(path + "test", json=config))
            self.assertEqual(upstream.call_args.kwargs["headers"]["Authorization"], "Bearer private-key")
            result = self.ok(c.post(path + "save", json=config))
            self.assertTrue(result["connection"]["saved"])
            self.assertNotIn("private-key", json.dumps(result))
            self.assertNotIn("private-key", c.get("/api/state").text)
            self.ok(c.post(path + "test", json={"auth": "keep"}))
            response = self.ok(c.post(path + "reset", json={}))
            self.assertFalse(response["connection"]["saved"])
            self.assertEqual(c.post(path + "test", json={"auth": "keep"}).status_code, 400)

    def test_featured_cache_privacy_and_outage(self):
        c = self.enterContext(self.client())
        base = "/api/featured/"
        self.assertEqual(c.get(base + "github").status_code, 401)
        self.ok(c.post("/api/login", json={"password": self.key}))
        with patch.object(main.sources, "featured", new_callable=AsyncMock) as feed:
            feed.return_value = [{"id": "73", "provider": "printables", "title": "Vase"}]
            first = self.ok(c.get(base + "printables"))
            self.assertFalse(first["stale"])
            self.assertEqual(first, self.ok(c.get(base + "printables?refresh=true")))
            feed.assert_awaited_once_with("printables")
            feed.side_effect = main.sources.SourceError("private upstream details")
            row = store.get("featured", "printables")
            row["attempted"] -= 3700
            row["fetched"] -= 3700
            store.put("featured", row)
            old = self.ok(c.get(base + "printables"))
            self.assertTrue(old["stale"])
            self.assertEqual(old["items"], first["items"])
            self.assertNotIn("private upstream", str(old))
            self.assertEqual(c.get(base + "github").status_code, 503)
            self.assertEqual(c.get(base + "github").status_code, 503)
            self.assertEqual(feed.await_count, 3)
            store.put("featured", {**row, "fetched": time.time() - 73 * 3600})
            self.assertEqual(c.get(base + "printables").status_code, 503)
            self.assertEqual(c.get(base + "nexprint").status_code, 422)
            with patch.dict(os.environ, {"THINGIVERSE_TOKEN": ""}):
                store.put("featured", {**row, "id": "thingiverse"})
                self.assertEqual(c.get(base + "thingiverse").status_code, 400)
            self.assertEqual(feed.await_count, 4)

    def test_desktop_start_policy(self):
        client = self.connected()
        path = "/api/studio/start"
        runtime = main.desktop_runtime
        launch = self.enterContext(patch.object(asyncio, "create_subprocess_exec", new_callable=AsyncMock))
        self.assertEqual(self.client().post(path).status_code, 401)
        self.assertEqual(client.post(path, headers={"Origin": "https://elsewhere.test"}).status_code, 403)
        with patch.object(main.updates, "locked", return_value=True):
            self.assertEqual(client.post(path).status_code, 409)
        with patch.object(runtime, "LAUNCHER", Path(__file__)):
            with patch.dict(os.environ, FORGESLICE_DESKTOP="external"):
                self.assertEqual(self.ok(client.post(path + "?allow_shared=true"))["studio_state"], "external")
            with patch.dict(os.environ, FORGESLICE_DESKTOP="off"):
                self.assertEqual(self.ok(client.post(path))["studio_state"], "disabled")
        with patch.object(runtime, "mode", return_value="shared"):
            self.assertEqual(self.ok(client.post(path))["studio_state"], "shared")
        with patch.object(main.studio, "sessions", {"other"}):
            self.assertEqual(self.ok(client.post(path))["studio_state"], "busy")
        launch.assert_not_called()

    def test_desktop_start_once_and_retry(self):
        client = self.connected()
        runtime = main.desktop_runtime
        self.enterContext(patch.object(runtime, "mode", return_value="builtin"))
        self.enterContext(patch.object(main.studio, "ready", return_value=False))
        launch = self.enterContext(patch.object(asyncio, "create_subprocess_exec", new_callable=AsyncMock))
        path = "/api/studio/start"
        self.assertEqual(self.ok(client.get("/api/updates"))["studio_state"], "builtin")
        launch.assert_not_called()
        launch.side_effect = OSError()
        self.assertEqual(self.ok(client.post(path))["studio_state"], "failed")
        launch.side_effect = None
        launch.return_value.returncode = None
        cleanup = self.enterContext(patch.object(runtime, "_stop_group", new_callable=AsyncMock))
        for _ in range(2):
            result = self.ok(client.post(path, json={"command": "ignored"}))
            self.assertEqual(result, {"studio": False, "studio_state": "starting"})
        self.assertEqual(launch.await_count, 2)
        args, options = launch.call_args
        self.assertEqual(args, ("/opt/venv/bin/python", "-I", str(store.ROOT / "app/desktop_guard.py")))
        self.assertTrue(options["start_new_session"])
        self.assertEqual(set(options["env"]), {"HOME", "PATH", "LANG", "FORGE_WIRE"})
        self.assertEqual(options["env"]["HOME"], str(self.data / "desktop"))
        folder = Path(options["env"]["FORGE_WIRE"])
        self.assertEqual(folder, runtime.wire())
        client.portal.call(runtime.shutdown)
        cleanup.assert_awaited_once()
        self.assertFalse(folder.exists())
        self.assertEqual(runtime.wire(), runtime.SHARED_WIRE)

    def test_desktop_ready_requires_socket_and_fresh_heartbeat(self):
        self.enterContext(patch.object(main.desktop_runtime, "wire", return_value=self.data))
        marker = self.data / "ready"
        marker.touch()
        (self.data / "orca.sock").touch()
        self.assertFalse(main.studio.ready())
        # Exercise legacy studio freshness without requiring AF_UNIX in the test sandbox.
        original = Path.lstat
        def inspect(path):
            return os.stat_result((0o140600,) + (0,) * 9) if path.name == "orca.sock" else original(path)
        with patch.object(Path, "lstat", inspect):
            self.assertTrue(main.studio.ready())
            os.utime(marker, (1, 1))
            self.assertFalse(main.studio.ready())
            snapshot = self.data / "desktop-plugins.json"
            snapshot.touch()
            self.assertTrue(main.studio.ready())
            os.utime(snapshot, (1, 1))
            self.assertFalse(main.studio.ready())
            marker.unlink()
            marker.symlink_to(snapshot)
            self.assertFalse(main.studio.ready())

    def test_desktop_relay_access_and_cleanup(self):
        from starlette.websockets import WebSocketDisconnect

        c = self.connected()
        path = "/api/studio/relay/"
        reader = AsyncMock(spec=asyncio.StreamReader)
        writer = MagicMock(spec=asyncio.StreamWriter)
        self.enterContext(patch.object(main.studio, "ready", return_value=True))
        display = self.enterContext(patch.object(main.studio, "_open_display", return_value=(reader, writer)))
        guest = self.client()
        self.assertEqual(guest.post(path + "open").status_code, 401)
        for headers in (
            {"Origin": "https://other.test"},
            {"Origin": "http://forge.test"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"X-ForgeSlice": "0"},
        ):
            self.assertEqual(c.post(path + "open", headers=headers).status_code, 403)
        with patch.object(main.updates, "locked", return_value=True):
            self.assertEqual(c.post(path + "open").status_code, 423)
        with patch.object(main.studio, "ready", return_value=False):
            self.assertEqual(c.post(path + "open").status_code, 503)
        with patch.object(main.studio, "sessions", {"websocket"}):
            self.assertEqual(c.post(path + "open").status_code, 409)
        display.assert_not_awaited()

        opened = c.post(path + "open")
        self.assertEqual(opened.headers["cache-control"], "no-store")
        token = self.ok(opened)["token"]
        headers = {"X-ForgeSlice-Desktop": token}
        self.assertEqual(self.ok(c.get("/api/updates"))["studio_state"], "busy")
        self.assertEqual(c.post(path + "open").status_code, 409)
        with self.assertRaises(WebSocketDisconnect), c.websocket_connect("wss://forge.test/api/studio/screen"):
            self.fail("A second controller connected")
        display.assert_awaited_once()
        self.ok(guest.post("/api/login", json={"password": self.key}))
        for action in ("read", "write", "close"):
            self.assertEqual(c.post(path + action).status_code, 410)
            self.assertEqual(guest.post(path + action, headers=headers).status_code, 410)
        writer.write.assert_not_called()
        reader.read.assert_not_awaited()
        writer.close.assert_not_called()
        reader.read.side_effect = [b"RFB 003.008\n", TimeoutError]
        frame = c.post(path + "read", headers=headers)
        self.assertEqual(frame.content, b"RFB 003.008\n")
        self.assertEqual(frame.headers["cache-control"], "no-store")
        self.assertEqual(c.post(path + "read", headers=headers).status_code, 204)
        self.assertEqual(c.post(path + "write", headers=headers, content=b"").status_code, 400)
        self.assertEqual(c.post(path + "write", headers=headers, content=b"x" * 65537).status_code, 413)
        self.assertEqual(c.post(path + "write", headers=headers, content=b"\x00\xff").status_code, 204)
        writer.write.assert_called_once_with(b"\x00\xff")
        writer.drain.assert_awaited_once()
        self.assertEqual(c.post(path + "close", headers=headers).status_code, 204)
        writer.close.assert_called_once()
        self.assertFalse(main.studio.sessions)
        self.assertIsNone(store.get("updates", "desktop"))
        self.assertEqual(c.post(path + "read", headers=headers).status_code, 410)

    def test_desktop_browser_handoff(self):
        c = self.connected()
        path = "/api/studio/bambu-login"
        start = {"action": "open"}
        self.assertEqual(self.client().post(path, json=start).status_code, 401)
        self.assertEqual(c.post(path, json=start).status_code, 409)
        self.enterContext(patch.object(main.studio, "ready", return_value=True))
        status = self.enterContext(patch.object(main.desktop_plugins, "inventory", return_value={}))
        reader, writer = AsyncMock(spec=asyncio.StreamReader), MagicMock(spec=asyncio.StreamWriter)
        self.enterContext(patch.object(main.studio, "_open_display", return_value=(reader, writer)))
        screen = self.ok(c.post("/api/studio/relay/open"))
        offer = {"url": "https://bambulab.com/sign-in?source=portal", "port": 40111, "attempt": "a" * 32}
        call = self.enterContext(patch.object(main.desktop_login, "request", new_callable=AsyncMock))
        guest = self.client()
        self.ok(guest.post("/api/login", json={"password": self.key}))
        self.assertEqual(guest.post(path, json=start).status_code, 409)
        for headers in ({"origin": "https://other.test"}, {"sec-fetch-site": "cross-site"}):
            self.assertEqual(c.post(path, json=start, headers=headers).status_code, 403)
        with patch.object(main.updates, "locked", return_value=True):
            self.assertEqual(c.post(path, json=start).status_code, 409)
        invalid = {"action": "finish", "attempt": offer["attempt"], "ticket": "never&code=no"}
        result = c.post(path, json=invalid)
        self.assertEqual(result.status_code, 400)
        self.assertNotIn("never", result.text)
        self.assertEqual(c.post(path, json=start).status_code, 409)
        call.assert_not_awaited()
        status.return_value = {"dialog": "login"}
        call.return_value = dict(offer, url="https://bambulab.com.evil.test/sign-in?source=portal")
        self.assertEqual(c.post(path, json=start).status_code, 409)
        call.return_value = dict(offer, unrelated="private")
        opened = c.post(path, json=start)
        self.assertEqual(opened.headers["cache-control"], "no-store")
        self.assertEqual(self.ok(opened), offer)
        owner = call.await_args.args[1]["owner"]
        call.return_value = {"accepted": True, "private": "not returned"}
        body = dict(invalid, ticket="disposable.sample", port=4444, redirect_url="https://other.test")
        self.assertEqual(self.ok(c.post(path, json=body)), {"accepted": True})
        self.assertEqual(call.await_args.args[1], dict(invalid, ticket="disposable.sample", owner=owner))
        c.post("/api/studio/relay/close", headers={"X-ForgeSlice-Desktop": screen["token"]})
        self.assertEqual(c.post(path, json=body).status_code, 409)

    def test_desktop_relay_proxy_and_lost_session(self):
        path = "/api/studio/relay/"
        self.enterContext(patch.object(main.studio, "ready", return_value=True))
        reader = AsyncMock(spec=asyncio.StreamReader)
        writer = MagicMock(spec=asyncio.StreamWriter)
        display = self.enterContext(patch.object(main.studio, "_open_display", return_value=(reader, writer)))
        # Browser connects via HTTPS. The private proxy hands the API an HTTP request.
        with TestClient(
            main.app,
            base_url="http://forge.test",
            headers={"X-ForgeSlice": "1", "Origin": "https://forge.test"},
        ) as proxied:
            self.ok(proxied.post("/api/login", json={"password": self.key}))
            self.assertEqual(proxied.post(path + "open").status_code, 403)
            proxied.headers["Sec-Fetch-Site"] = "same-origin"
            display.side_effect = OSError()
            self.assertEqual(proxied.post(path + "open").status_code, 503)
            self.assertFalse(main.studio.sessions)
            display.side_effect = None
            token = self.ok(proxied.post(path + "open"))["token"]
            headers = {"X-ForgeSlice-Desktop": token}
            reader.read.return_value = b""
            self.assertEqual(proxied.post(path + "read", headers=headers).status_code, 410)
            self.assertFalse(main.studio.sessions)
            other = self.ok(proxied.post(path + "open"))["token"]
            self.assertNotEqual(other, token)
            self.assertEqual(proxied.post(path + "close", headers=headers).status_code, 410)
            with patch.object(main.updates, "locked", return_value=True):
                result = proxied.post(path + "write", headers={"X-ForgeSlice-Desktop": other}, content=b"x")
                self.assertEqual(result.status_code, 423)
            writer.write.assert_not_called()
            self.assertFalse(main.studio.sessions)

        c = self.connected()
        self.ok(c.post(path + "open"))
        abandoned = next(iter(main.studio.sessions))
        abandoned.seen -= 30
        c.portal.call(abandoned.watch, main.updates.locked)
        self.assertFalse(main.studio.sessions)
        token = self.ok(c.post(path + "open"))["token"]
        self.ok(c.post("/api/logout"))
        self.assertEqual(c.post(path + "read", headers={"X-ForgeSlice-Desktop": token}).status_code, 401)
        client = next(iter(main.studio.sessions))
        c.portal.call(client.watch, main.updates.locked)
        self.assertFalse(main.studio.sessions)

    def test_desktop_policy_and_exchange(self):
        from starlette.websockets import WebSocketDisconnect

        from app import studio

        with (
            patch.object(studio, "ready", return_value=True),
            patch.object(studio, "EXCHANGE", self.data / "exchange"),
        ):
            studio.EXCHANGE.mkdir()
            with self.client() as guest:
                with (
                    self.assertRaises(WebSocketDisconnect),
                    guest.websocket_connect(
                        "wss://forge.test/api/studio/screen", headers={"origin": "https://forge.test"}
                    ),
                ):
                    self.fail()
            c = self.connected()
            with (
                self.assertRaises(WebSocketDisconnect),
                c.websocket_connect(
                    "wss://forge.test/api/studio/screen", headers={"origin": "https://other.invalid"}
                ),
            ):
                self.fail()
            plugin = b"# plain upload only\n"
            for name in ("example.py", "source_any.py"):
                self.ok(
                    c.post(
                        "/api/studio/plugin",
                        files={"file": (name, plugin)},
                        data={"sha256": hashlib.sha256(plugin).hexdigest()},
                    )
                )
                self.assertEqual((studio.EXCHANGE / name).read_bytes(), plugin)
                self.assertEqual(
                    c.post(
                        "/api/studio/plugin",
                        files={"file": (name, plugin)},
                        data={"sha256": hashlib.sha256(plugin).hexdigest()},
                    ).status_code,
                    400,
                )
            for name in ("../illegal.py", "other.sh", "user.json", "x.py/other.py"):
                self.assertEqual(
                    c.post(
                        "/api/studio/plugin",
                        files={"file": (name, plugin)},
                        data={"sha256": hashlib.sha256(plugin).hexdigest()},
                    ).status_code,
                    400,
                )
            m = self.sample(c)
            copy = self.ok(c.post("/api/studio/export/" + m["id"]))["name"]
            os.utime(studio.EXCHANGE / copy, (1, 1))
            (studio.EXCHANGE / "link.stl").symlink_to(self.data / "forge.db")
            self.assertEqual(
                c.post("/api/studio/plugin", files={"file": ("link.stl", plugin)}).status_code, 400
            )
            files = self.ok(c.get("/api/studio/files"))
            self.assertEqual([f["name"] for f in files], [copy])
            imported = self.ok(c.post("/api/studio/import/" + files[0]["id"]))
            self.assertEqual(imported["format"], "STL")
            self.assertNotEqual(imported["id"], m["id"])
            self.assertEqual(store.records("jobs"), [])

    def test_bambu_setup_hints_are_bounded_and_private(self):
        from app import desktop_plugins as desk

        config = self.data / ".config/OrcaSlicer"
        config.mkdir(parents=True)
        file = config / "OrcaSlicer.conf"
        snapshot = self.data / desk.SNAPSHOT
        for flags, step in (
            ({"cloud_providers": "orca"}, "cloud"),
            ({"cloud_providers": "orca;bbl"}, "home"),
            ({"cloud_providers": "orca;bbl", "installed_networking": False}, "network"),
            ({"stealth_mode": True, "cloud_providers": "bbl"}, "stealth"),
            ({"hide_login_side_panel": "true"}, "panel"),
            ({"cloud_providers": "notbbl"}, "cloud"),
            ({"cloud_providers": []}, None),
        ):
            with self.subTest(step=step):
                raw = json.dumps({
                    "app": {**flags, "user": "private-email"},
                    "local_machines": {"secret": {"access_code": "12345678"}},
                }) + "\n# MD5 checksum unused\n"
                file.write_text(raw)
                desk.publish(self.data, self.data, "login")
                info = desk.inventory(self.data)
                self.assertEqual(info.get("bambu_hint"), step)
                self.assertEqual(info["dialog"], "login")
                self.assertEqual(file.read_text(), raw)
                for value in ("private-email", "secret", "12345678"):
                    self.assertNotIn(value, snapshot.read_text())
        file.write_text('{"app": {}, "firstguide": {"finish": false}}')
        self.assertEqual(desk.collect(self.data)["bambu_hint"], "wizard")
        file.write_text('{"app": {}, "firstguide": {"finish": true}}')
        self.assertEqual(desk.collect(self.data)["bambu_hint"], "cloud")
        file.rename(config / "private")
        file.symlink_to(config / "private")
        self.assertIsNone(desk.collect(self.data)["bambu_hint"])
        file.unlink()
        file.write_text('{"app": {"stealth_mode": true}}' + " " * 1048576)
        self.assertIsNone(desk.collect(self.data)["bambu_hint"])
        file.write_text("{")
        self.assertIsNone(desk.collect(self.data)["bambu_hint"])
        file.unlink()
        os.mkfifo(file)
        self.assertIsNone(desk.collect(self.data)["bambu_hint"])
        snapshot.write_text('{"plugins":[],"dialog":"private-title","bambu_hint":["secret"]}')
        self.assertEqual(desk.inventory(self.data), {"available": True, "plugins": [], "network_library": False})

    def test_bambu_active_window_bounds_and_privacy(self):
        from app import desktop_plugins as desk

        snapshot = self.data / desk.SNAPSHOT
        with patch.object(desk.subprocess, "run") as run:
            run.return_value.returncode = 0
            geometry = b"\nWINDOW=4194596\nX=524\nY=325\nWIDTH=836\nHEIGHT=539\nSCREEN=0\n"
            for title, dialog in (
                (b"Private project - OrcaSlicer", None), (b"Login", "login"),
                (b"Setup Wizard", "wizard"), (b"Preferences", "preferences"),
                (b"OrcaSlicer", "prompt"), (b"Downloading Bambu Network Plug-in", "download"),
            ):
                with self.subTest(title=title):
                    run.return_value.stdout = title + geometry
                    desk.publish(self.data, self.data, *desk._active_window())
                    info = desk.inventory(self.data)
                    self.assertEqual(info.get("dialog"), dialog)
                    self.assertEqual(info["bounds"], [520, 273, 840, 591] if dialog else [524, 325, 836, 539])
                    self.assertNotIn(title.decode(), snapshot.read_text())
                    self.assertNotIn("4194596", snapshot.read_text())
            for title in (b"Private window", b"Private\nLogin", b"Login\nX=1"):
                run.return_value.stdout = title + geometry
                self.assertEqual(desk._active_window(), (None, None))
            run.side_effect = OSError
            self.assertEqual(desk._active_window(), (None, None))
        for bad in ([0, 0, 2000, 400], [0, -5, 50, 20], [5, 5, 0, 1], [True, 1, 2, 3],
                    ["secret", 0, 1, 2], [1, 2, 3], {"private": True}):
            snapshot.write_text(json.dumps({"plugins": [], "bounds": bad}))
            self.assertNotIn("bounds", desk.inventory(self.data))

    def test_plugin_desktop_inventory(self):
        from app import desktop_plugins as desk
        from app import studio

        c = self.connected()
        path = "/api/studio/plugins"
        self.assertEqual(self.client().get(path).status_code, 401)
        with patch.object(main.desktop_runtime, "wire", return_value=self.data), patch.object(studio, "ready", return_value=True):
            self.assertEqual(self.ok(c.get(path)), {"available": False})
            config = self.data / ".config/OrcaSlicer"
            root = config / "orca_plugins"
            cloud = root / "_subscribed/private-user/private-id"
            cloud.mkdir(parents=True)
            network = config / "plugins"
            network.mkdir()
            (network / "libbambu_networking_01.01.00.so").touch()
            row = {
                "plugin_name": "World",
                "installed_version": "1.2.3",
                "enabled": True,
                "installed_from": "cloud",
            }
            (cloud / ".install_state.json").write_text(
                json.dumps({**row, "permissions": ["secret"], "cloud_uuid": "private-id"})
            )
            for name in ("local", "broken", "link", "pipe"):
                (root / name).mkdir()
            (root / "local/.install_state.json").write_text('{"plugin_name":"Local","enabled":false}')
            (root / "broken/.install_state.json").write_text("{")
            outside = self.data / "private"
            outside.mkdir()
            (outside / ".install_state.json").write_text('{"plugin_name":"secret"}')
            (root / "other").symlink_to(outside)
            (root / "link/.install_state.json").symlink_to(outside / ".install_state.json")
            os.mkfifo(root / "pipe/.install_state.json")
            desk.publish(self.data, self.data)
            snapshot = self.data / desk.SNAPSHOT
            self.assertNotIn("private", snapshot.read_text())
            self.assertNotIn("secret", snapshot.read_text())
            state = self.ok(c.get(path))
            self.assertTrue(state["network_library"])
            self.assertEqual(
                state["plugins"],
                [
                    {
                        "plugin_name": "Local",
                        "installed_version": "",
                        "enabled": False,
                        "installed_from": "local",
                    },
                    row,
                ],
            )
            snapshot.write_text(
                json.dumps({"plugins": [None, {**row, "token": "secret"}], "token": "secret"})
            )
            self.assertEqual(
                self.ok(c.get(path)), {"available": True, "plugins": [row], "network_library": False}
            )
            for value in ("[1]", "{}", "x" * 66000):
                snapshot.write_text(value)
                self.assertFalse(self.ok(c.get(path))["available"])
            desk.publish(self.data, self.data)
            os.utime(snapshot, (1, 1))
            self.assertFalse(self.ok(c.get(path))["available"])
            snapshot.unlink()
            snapshot.symlink_to(outside / ".install_state.json")
            self.assertFalse(self.ok(c.get(path))["available"])

    def test_plugin_makerworld_download(self):
        import httpx

        from app import plugins, studio

        path = "/api/studio/makerworld"
        c = self.connected()
        self.assertEqual(self.client().get(path).status_code, 401)
        payload = b"# harmless fixture only"
        digest = hashlib.sha256(payload).hexdigest()
        requests = []
        response = [b"wrong"]

        def mock(request):
            requests.append(request)
            return httpx.Response(200, stream=httpx.ByteStream(response[0]))

        client = httpx.AsyncClient

        def transport(**kwargs):
            self.assertFalse(kwargs["follow_redirects"])
            return client(transport=httpx.MockTransport(mock))

        with (
            patch.object(studio, "ready", return_value=True),
            patch.object(studio, "EXCHANGE", self.data / "exchange"),
            patch.object(plugins, "MAKER_SHA", digest),
            patch.object(plugins.httpx, "AsyncClient", transport),
        ):
            studio.EXCHANGE.mkdir()
            review = self.ok(c.get(path))
            self.assertEqual(review["sha256"], digest)
            self.assertEqual(c.post(path, data={"sha256": "unreviewed"}).status_code, 400)
            self.assertFalse(requests)
            for data in (b"wrong", b"x" * 300000):
                response[0] = data
                self.assertEqual(c.post(path, data={"sha256": digest}).status_code, 400)
                self.assertFalse(list(studio.EXCHANGE.iterdir()))
            response[0] = payload
            copied = self.ok(c.post(path, data={"sha256": digest, "url": "https://example.invalid"}))
            self.assertEqual(copied["name"], "makerworld_tab.py")
            self.assertEqual((studio.EXCHANGE / copied["name"]).read_bytes(), payload)
            self.assertEqual(requests[-1].url.host, "raw.githubusercontent.com")
            self.assertIn(plugins.MAKER_COMMIT, requests[-1].url.path)
            self.assertEqual(c.post(path, data={"sha256": digest}).status_code, 400)
            with patch.object(studio, "ready", return_value=False):
                count = len(requests)
                self.assertEqual(c.post(path, data={"sha256": digest}).status_code, 400)
                self.assertEqual(count, len(requests))

    def test_plugin_platform_metadata_and_confirmation(self):
        c = self.connected()
        from app import studio

        with (
            patch.object(studio, "ready", return_value=True),
            patch.object(studio, "EXCHANGE", self.data / "exchange"),
            patch("app.plugins.interpreter", return_value=(3, 12)),
        ):
            studio.EXCHANGE.mkdir()

            def wheel(tag):
                f = io.BytesIO()
                with ZipFile(f, "w") as z:
                    z.writestr("demo-1.dist-info/WHEEL", "Wheel-Version: 1.0\nTag: " + tag)
                return {"file": ("demo-1-py3-none-any.whl", f.getvalue())}

            for file in (
                wheel("cp312-cp312-win_amd64"),
                wheel("cp311-cp311-linux_x86_64"),
                wheel("py3-none-macosx_11_0_arm64"),
                {"file": ("wrong.whl", b"bad")},
                {"file": ("name_win_x86_64.py", b"pass")},
            ):
                self.assertEqual(c.post("/api/studio/inspect", files=file).status_code, 400)
            file = wheel("py3-none-any")
            result = self.ok(c.post("/api/studio/inspect", files=file))
            self.assertEqual(result["tag"], "py3-none-any")
            self.assertEqual(
                c.post("/api/studio/plugin", files=file, data={"sha256": "a" * 64}).status_code, 400
            )
            self.assertFalse(list(studio.EXCHANGE.iterdir()))
            self.ok(c.post("/api/studio/plugin", files=file, data={"sha256": result["sha256"]}))
            p = studio.EXCHANGE / result["name"]
            os.utime(p, (1, 1))
            entry = self.ok(c.get("/api/studio/exchange"))[0]
            p.write_bytes(b"changed")
            self.assertEqual(c.delete("/api/studio/exchange/" + entry["id"]).status_code, 400)
            self.assertTrue(p.exists())
            os.utime(p, (2, 2))
            entry = self.ok(c.get("/api/studio/exchange"))[0]
            self.ok(c.delete("/api/studio/exchange/" + entry["id"]))
            self.assertFalse(p.exists())

    @unittest.skipUnless(orca.available(), "Install the actual OrcaSlicer engine")
    def test_project_export_round_trip_and_send_isolation(self):
        from app import studio

        c = self.connected()
        printer = self.printer(c)
        m = self.sample(c)
        payload = {
            "model": m["id"],
            "kind": "project",
            "machine": "k1max",
            "scale": 0.75,
            "options": {
                "filament": "PETG",
                "infill": 31,
                "walls": 4,
                "copies": 2,
                "supports": "tree-bed",
            },
        }
        row = self.ok(c.post("/api/jobs", json=payload))
        for _ in range(200):
            row = store.get("jobs", row["id"])
            if row["state"] not in ("queued", "slicing"):
                break
            time.sleep(0.1)
        self.assertEqual(row["state"], "ready", row)
        base = "/api/jobs/" + row["id"]
        for route in ("/download", "/layer?n=0", "/toolpaths"):
            self.assertEqual(c.get(base + route).status_code, 400)
        self.assertEqual(
            c.post(
                base + "/send",
                json={"request_id": "f" * 20, "printer": printer["id"], "revision": printer["revision"]},
            ).status_code,
            400,
        )
        self.device.upload.assert_not_called()
        body = c.get(base + "/project").content
        self.assertEqual(hashlib.sha256(body).hexdigest(), row["metrics"]["sha256"])
        with ZipFile(io.BytesIO(body)) as z:
            self.assertFalse(any(n.endswith(".gcode") for n in z.namelist()))
            data = json.loads(z.read("Metadata/project_settings.config"))
            self.assertEqual(data["filament_type"], ["PETG"])
            self.assertEqual(data["sparse_infill_density"], "31%")
            self.assertIn("START_PRINT", data["machine_start_gcode"])
        with (
            patch.object(studio, "ready", return_value=True),
            patch.object(studio, "EXCHANGE", self.data / "exchange"),
        ):
            studio.EXCHANGE.mkdir()
            copied = self.ok(c.post(base + "/desktop"))
            self.assertEqual(self.ok(c.post(base + "/desktop")), copied)
            file = studio.EXCHANGE / copied["name"]
            self.assertEqual(file.read_bytes(), body)
            os.utime(file, (1, 1))
            entry = self.ok(c.get("/api/studio/files"))[0]
            remote = self.ok(c.post("/api/studio/import/" + entry["id"]))
            self.assertEqual(remote["category"], "Orca desktop")
            self.assertEqual(remote["meta"]["dimensions"][2], 15)
            controls = self.ok(c.get("/api/models/" + remote["id"] + "/controls"))
            self.assertEqual(controls["walls"], 4)
            self.assertEqual(controls["infill"], 31)
            self.assertEqual(controls["supports"], "tree-bed")
            for key in ("filament", "temp", "nozzle", "machine_start_gcode", "post_process", "copies"):
                self.assertNotIn(key, controls)
            self.assertEqual(len(store.records("jobs")), 1)

    def test_release_version_is_consistent(self):
        client = self.connected()
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(self.ok(client.get("/api/system"))["version"], __version__)
        self.assertEqual(self.ok(client.get("/api/state"))["version"], __version__)
        self.assertEqual(main.app.version, __version__)
        self.assertTrue(main.sources.UA.startswith(f"ForgeSlice/{__version__} "))

    def test_diagnostics_privacy_and_status(self):
        c = self.connected()
        self.printer(c, api_key="private-key", name="Private line", url="http://printer.invalid:7125")
        self.sample(c)
        self.device.status.return_value = dict(
            ready=True, state="standby", queue=0, filename="secret.3mf", other="private-key"
        )
        system = c.get("/api/system")
        self.assertEqual(self.ok(system)["printers"], 1)
        self.assertEqual(system.json()["models"], 1)
        self.device.status.assert_not_awaited()
        probe = c.post("/api/system/printers")
        self.assertTrue(self.ok(probe)[0]["ready"])
        for word in (
            "Private line",
            "printer.invalid",
            "private-key",
            "secret.3mf",
            "axis.stl",
            self.key,
        ):
            self.assertNotIn(word, system.text + probe.text)
        self.device.status.side_effect = TimeoutError
        self.assertEqual(self.ok(c.post("/api/system/printers"))[0]["state"], "offline")
        self.device.upload.assert_not_called()
        self.device.control.assert_not_called()

    def test_mobile_addons_only_accept_whitelisted_options(self):
        c = self.connected()
        for item in self.ok(c.get("/api/state"))["catalog"]:
            self.ok(c.post("/api/addons/preview", json=item))
            saved = self.ok(c.post("/api/addons", json=item))
            self.assertEqual(saved["changes"], item["changes"])
            self.ok(c.post("/api/addons", json=item))
            self.assertEqual(len(store.records("addons")), 1)
            self.ok(c.delete("/api/addons/" + saved["id"]))
        for changes in (
            {"temp": 280},
            {"script": "bad"},
            {"infill": 110},
            {"pattern": "bad"},
            {"walls": True},
            {"walls": None},
            {},
        ):
            self.assertEqual(c.post("/api/addons", json={**item, "changes": changes}).status_code, 400)
        self.assertEqual(c.post("/api/addons", json={**item, "version": 2}).status_code, 400)

    def test_release_checks_and_rollback_policy(self):
        from app import updates

        c = self.connected()
        with (
            patch.object(updates, "installed", return_value="2.5.4"),
            patch.object(updates, "fetch", return_value=("2.5.5", "a" * 64)) as fetch,
        ):
            self.assertTrue(self.ok(c.post("/api/updates/check"))["newer"])
            self.ok(c.post("/api/updates/check"))
            fetch.assert_called_once()
            self.assertEqual(c.post("/api/updates/update").status_code, 400)
            updates.plan("2.5.3", False)
            self.assertEqual(self.ok(c.post("/api/updates/update"))["requested"], "update")
            self.ok(c.post("/api/updates/cancel"))
            self.assertTrue(self.ok(c.post("/api/updates/auto"))["auto"])
            with patch("builtins.print") as output:
                updates.plan("2.5.3", True)
                output.assert_not_called()
                updates.plan("2.5.3", False)
                output.assert_called_with("auto", "2.5.5")
            self.assertFalse(self.ok(c.post("/api/updates/rollback"))["auto"])
            updates.mark("done", "2.5.4")
            self.assertEqual(self.ok(c.get("/api/updates"))["requested"], "")
            self.assertEqual(c.post("/api/updates/unknown").status_code, 400)
            self.assertEqual(
                c.post("/api/updates/check", headers={"Origin": "https://other.invalid"}).status_code,
                403,
            )

    def test_updater_lease_and_print_guard(self):
        from app import updates

        c = self.connected()
        m = self.sample(c)
        self.printer(c)
        with patch.object(updates, "Printer") as printer:
            printer.return_value.status = AsyncMock(return_value={"ready": False, "state": "printing"})
            self.assertEqual(updates.cli(["reserve"]), 3)
            self.assertFalse(updates.locked())
            printer.return_value.status.side_effect = TimeoutError()
            self.assertEqual(updates.cli(["reserve"]), 3)
            printer.return_value.status = AsyncMock(return_value={"ready": True})
            for key in ("transfer", "desktop"):
                updates.save(key, until=time.time() + 30)
                self.assertEqual(updates.cli(["reserve"]), 3)
                updates.save(key, until=0)
            store.put("jobs", dict(id="busy", state="slicing"))
            self.assertEqual(updates.cli(["reserve"]), 3)
            store.remove("jobs", "busy")
            self.assertEqual(updates.cli(["reserve"]), 0)
            self.assertTrue(updates.locked())
            self.assertEqual(
                c.post("/api/jobs", json={"model": m["id"], "machine": "k1max"}).status_code, 409
            )
            self.assertEqual(c.post("/api/jobs/none/send", json={}).status_code, 409)
            self.assertEqual(c.get("/health").status_code, 200)
            updates.mark("restored")
            self.assertFalse(updates.locked())

    def test_first_setup_needs_code_and_password_survives_restart(self):
        os.environ.pop("FORGESLICE_PASSWORD")
        path = self.data / "setup-code"
        phrase = "  New passphrase 🛠  "
        with self.client() as c:
            self.assertEqual(self.ok(c.get("/api/login")), {"mode": "setup"})
            code = path.read_text().strip()
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertRegex(code, r"^[0-9]{10}$")
            self.assertFalse((self.data / "access-key").exists())
            self.assertEqual(c.post("/api/password", json={"new_password": phrase}).status_code, 401)
            self.assertEqual(c.post("/api/login", json={"password": code}).status_code, 403)
        with self.client() as c:
            self.assertEqual(code, path.read_text().strip())
            body = dict(password=phrase, setup_code=code)
            for changes, expected in [
                (dict(setup_code="different"), 403),
                (dict(password="short"), 400),
                (dict(password=" " * 12), 400),
                (dict(password="x" * 513), 400),
                (dict(password=[phrase]), 422),
            ]:
                result = c.post("/api/login", json={**body, **changes})
                self.assertEqual(result.status_code, expected)
                self.assertNotIn(code, result.text)
                self.assertNotIn(phrase, result.text)
                self.assertEqual(c.get("/api/state").status_code, 401)
            self.ok(c.post("/api/login", json=body))
            self.assertFalse(path.exists())
            self.assertEqual(self.ok(c.get("/api/state"))["password_mode"], "password")
            self.assertEqual(c.post("/api/login", json=body).status_code, 409)
            saved = store.get("auth", "password")
            self.assertNotIn("passphrase", json.dumps(saved))
            for target in ("/api/state", "/api/system", "/api/login"):
                result = c.get(target)
                self.assertNotIn(saved["scrypt"], result.text)
                self.assertNotIn(phrase, result.text)
                self.assertNotIn(code, result.text)
            token = c.cookies[main.COOKIE]
        with self.client() as c:
            self.assertFalse(path.exists())
            c.cookies.set(main.COOKIE, token, domain="forge.test", path="/")
            self.ok(c.get("/api/state"))
            c.cookies.clear()
            self.assertEqual(c.post("/api/login", json={"password": phrase.strip()}).status_code, 403)
            self.ok(c.post("/api/login", json={"password": phrase}))

    def test_existing_cookie_can_retire_legacy_key_once(self):
        os.environ.pop("FORGESLICE_PASSWORD")
        self.data.mkdir(exist_ok=True)
        path = self.data / "access-key"
        path.write_text(self.key)
        with self.client() as c:
            token = "old-browser-cookie"
            store.put(
                "sessions",
                {
                    "id": hmac.new(self.key.encode(), token.encode(), hashlib.sha256).hexdigest(),
                    "expires": time.time() + 600,
                },
            )
            c.cookies.set(main.COOKIE, token, domain="forge.test", path="/")
            self.assertEqual(self.ok(c.get("/api/state"))["password_mode"], "legacy")
            self.assertFalse((self.data / "setup-code").exists())
            self.printer(c)
            body = {"new_password": "Workshop test passphrase"}
            self.assertEqual(
                c.post("/api/password", json=body, headers={"Origin": "https://other.test"}).status_code,
                403,
            )
            self.ok(c.post("/api/password", json=body))
            self.assertNotEqual(c.cookies[main.COOKIE], token)
            self.assertFalse(path.exists())
            self.assertEqual(len(self.ok(c.get("/api/state"))["printers"]), 1)
            self.assertEqual(c.post("/api/password", json=body).status_code, 403)
            c.cookies.clear()
            c.cookies.set(main.COOKIE, token)
            self.assertEqual(c.get("/api/state").status_code, 401)
            self.assertEqual(c.post("/api/login", json={"password": self.key}).status_code, 403)
            c.cookies.clear()
            self.ok(c.post("/api/login", json={"password": body["new_password"]}))
            self.assertEqual(len(store.records("sessions")), 2)
            new = {"new_password": "second password here"}
            self.assertEqual(
                c.post("/api/password", json={**new, "current_password": "wrong"}).status_code, 403
            )
            self.ok(c.post("/api/password", json={**new, "current_password": body["new_password"]}))
            self.assertEqual(len(store.records("sessions")), 1)
            self.ok(c.get("/api/state"))
            self.assertEqual(
                c.post("/api/login", json={"password": body["new_password"]}).status_code, 403
            )
            self.ok(c.post("/api/login", json={"password": new["new_password"]}))

    def test_console_reset_and_stale_setup(self):
        os.environ.pop("FORGESLICE_PASSWORD")
        with self.client() as c:
            old = main.password.current()
            self.ok(c.post("/api/login", json={"setup_code": old.key, "password": "workshop phrase"}))
            with self.assertRaisesRegex(ValueError, "changed"):
                main.password.replace(old, "stale setup password")
            with (
                patch.object(main.password.sys.stdin, "isatty", return_value=True),
                patch.object(main.password, "getpass", return_value="fresh console phrase"),
                patch("builtins.print"),
            ):
                main.password.main()
            self.assertEqual(c.get("/api/state").status_code, 401)
            self.assertEqual(c.post("/api/login", json={"password": "workshop phrase"}).status_code, 403)
            self.ok(c.post("/api/login", json={"password": "fresh console phrase"}))

    def test_managed_password_cannot_be_overridden(self):
        c = self.connected()
        self.assertEqual(self.ok(c.get("/api/login"))["mode"], "managed")
        self.assertFalse((self.data / "setup-code").exists())
        response = c.post(
            "/api/password", json={"current_password": self.key, "new_password": "new managed password"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(store.get("auth", "password"))
        self.ok(c.post("/api/login", json={"password": self.key}))

    def test_session_csrf_cookie_and_revocation(self):
        with self.client() as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/api/state").status_code, 401)
            self.assertEqual(client.post("/api/login", json={"password": "wrong"}).status_code, 403)
            credentials = {"password": self.key}
            for headers in ({"Origin": "https://unrelated.example"}, {"x-forgeslice": ""}):
                result = client.post("/api/login", json=credentials, headers=headers)
                self.assertEqual(result.status_code, 403)
            result = client.post("/api/login", json=credentials)
            self.ok(result)
            cookie = result.headers["set-cookie"].lower()
            for attribute in ("httponly", "samesite=strict", "secure"):
                self.assertIn(attribute, cookie)
            token = client.cookies[main.COOKIE]
            state = client.get("/api/state")
            self.assertEqual(state.headers["cache-control"], "no-store")
            self.assertNotIn(self.key, state.text)
            self.assertNotIn(token, state.text)
            self.assertNotEqual(store.records("sessions")[0]["id"], token)
            self.ok(client.post("/api/logout"))
            client.cookies.set(main.COOKIE, token)
            self.assertEqual(client.get("/api/state").status_code, 401)

    def test_login_limit(self):
        with self.client() as client:
            for _ in range(10):
                self.assertEqual(client.post("/api/login", json={"password": "bad"}).status_code, 403)
            self.assertEqual(client.post("/api/login", json={"password": self.key}).status_code, 429)

    def test_library_preview_download_and_restart(self):
        with self.client() as client:
            self.ok(client.post("/api/login", json={"password": self.key}))
            token = client.cookies[main.COOKIE]
            row = self.sample(client)
            self.assertEqual(row["meta"]["dimensions"], [20, 20, 20])
            self.assertGreater(row["meta"]["triangles"], 0)
            endpoint = "/api/models/" + row["id"]
            preview = client.get(endpoint + "/preview")
            self.assertEqual(preview.headers["content-type"], "model/stl")
            self.assertEqual(preview.content, client.get(endpoint + "/preview").content)
            self.assertTrue(preview.content.startswith(b"ForgeSlice"))
            self.assertEqual(client.get(endpoint + "/preview?plate=missing").status_code, 400)
            self.assertEqual(
                client.get(endpoint + "/download").content,
                (main.ROOT / "samples" / "axis.stl").read_bytes(),
            )
            self.ok(
                client.patch(
                    endpoint,
                    json={
                        "favorite": True,
                        "title": "Favorite cube",
                        "category": "Fits",
                        "notes": "Use PLA",
                    },
                )
            )
            store.put("jobs", {"id": "interrupted", "model": row["id"], "state": "slicing"})
        self.assertTrue((self.data / "forge.db").is_file())
        with self.client() as client:
            client.cookies.set(main.COOKIE, token)
            state = self.ok(client.get("/api/state"))
            self.assertTrue(state["models"][0]["favorite"])
            self.assertEqual(state["models"][0]["title"], "Favorite cube")
            self.assertEqual(state["jobs"][0]["state"], "failed")
            self.ok(client.delete(endpoint))
            self.assertEqual(client.get(endpoint + "/preview").status_code, 404)
            self.assertFalse((main.MODELS / row["id"]).exists())

    def test_upload_and_profile_import(self):
        client = self.connected()
        stl = (main.ROOT / "samples" / "axis.stl").read_bytes()
        for name, contents in (
            ("bad.stl", b"Not geometry"),
            ("toolpath.gcode", b"G28"),
            ("bad.3mf", b"PK\x03\x04"),
            ("empty.stl", b""),
        ):
            reply = client.post("/api/upload", files={"file": (name, contents)})
            self.assertEqual(reply.status_code, 400, reply.text)
        model = self.ok(client.post("/api/upload", files={"file": ("cube.STL", stl)}))
        self.assertEqual(model["format"], "STL")
        self.assertEqual(model["provider"], "local")
        profile = {
            "name": "Travel",
            "type": "process",
            "wall_loops": "4",
            "post_process": ["user supplied script"],
        }
        uploaded = self.ok(
            client.post("/api/profiles", files={"file": ("print.json", json.dumps(profile))})
        )
        self.assertEqual(uploaded[0]["defaults"]["walls"], 4)
        self.assertNotIn("user supplied script", next(main.PROFILES.glob("*.json")).read_text())
        preset = self.ok(
            client.post("/api/presets", json={"name": "PETG part", "options": {"walls": 4}})
        )
        self.assertEqual(self.ok(client.get("/api/state"))["presets"][0]["id"], preset["id"])
        self.ok(client.delete("/api/presets/" + preset["id"]))
        self.ok(client.delete("/api/profiles/" + uploaded[0]["id"]))
        self.assertEqual(self.ok(client.get("/api/state"))["profiles"], [])

    def test_nexprint_download_upload_and_source(self):
        client = self.connected()
        self.assertFalse(self.ok(client.get("/api/state"))["nexprint_inbox"])
        self.assertEqual(client.get("/api/nexprint/inbox").status_code, 400)
        path = "/api/nexprint/upload"
        payload = {"file": ("cube.STL", (main.ROOT / "samples/axis.stl").read_bytes())}
        for url in [
            "https://nexprint.com@example.org/models/G123",
            "https://www.nexprint.com.evil.test/models/G123",
            "https://nexprint.com:123/models/G123",
            "http://nexprint.com/models/G123",
            "https://nexprint.com/models/..%2Fbad",
            "https://nexprint.com/redirect",
        ]:
            self.assertEqual(client.post(path, data={"source_url": url}, files=payload).status_code, 400)
        self.assertFalse(store.records("models"))
        url = "https://nexprint.com/models/G6809973?utm_source=discard&printConfigId=314#ignored"
        res = self.ok(client.post(path, data={"source_url": url}, files=payload))
        self.assertEqual(res["provider"], "nexprint")
        self.assertEqual(res["category"], "Nexprint")
        self.assertEqual(res["url"], "https://www.nexprint.com/en/models/G6809973?printConfigId=314")
        self.assertEqual(res["meta"]["dimensions"], [20] * 3)
        self.assertEqual(client.get(res["image"]).status_code, 200)
        self.assertEqual(client.post(path, files={"file": ("bad.stl", b"G28")}).status_code, 400)
        self.assertEqual(client.post(path, files={"file": ("bad.gcode", b"G28")}).status_code, 400)
        self.assertFalse(store.records("jobs"))
        self.ok(client.post("/api/logout"))
        self.assertEqual(client.get("/api/nexprint/inbox").status_code, 401)
        self.assertEqual(client.post(path, files=payload).status_code, 401)

    def test_nexprint_3mf_picks_geometry_only(self):
        client = self.connected()
        src = io.BytesIO()
        with ZipFile(src, "w") as archive:
            archive.writestr(
                "3D/3dmodel.model",
                """<model unit="millimeter"><resources><object id="1"><mesh><vertices>
                <vertex x="0" y="0" z="0"/><vertex x="20" y="0" z="0"/>
                <vertex x="0" y="15" z="0"/><vertex x="0" y="0" z="8"/>
                </vertices><triangles>
                <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>
                <triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/>
                </triangles></mesh></object></resources>
                <build><item objectid="1"/></build></model>""",
            )
            archive.writestr("Metadata/plate_1.gcode", "; DO_NOT_EXECUTE")
        row = self.ok(
            client.post("/api/nexprint/upload", files={"file": ("Nexprint.3mf", src.getvalue())})
        )
        self.assertEqual(row["format"], "3MF")
        self.assertEqual(row["meta"]["dimensions"], [20, 15, 8])
        response = client.get("/api/models/" + row["id"] + "/preview")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"DO_NOT_EXECUTE", response.content)
        self.assertFalse(store.records("jobs"))
        self.printers.assert_not_called()

    def test_nexprint_read_only_inbox(self):
        folder = self.data / "incoming"
        folder.mkdir()
        os.environ["NEXPRINT_INBOX"] = str(folder)
        client = self.connected()
        self.assertTrue(self.ok(client.get("/api/state"))["nexprint_inbox"])
        content = (main.ROOT / "samples/axis.stl").read_bytes()
        path = folder / "Cube.STL"
        for name in ("Cube.STL", ".secret.stl", "test.crdownload", "bad.gcode", "busy.3mf", "link.stl"):
            p = folder / name
            p.write_bytes(content)
            os.utime(p, (10, 10))
        os.link(folder / "link.stl", folder / "other.stl")
        (folder / "alias.stl").symlink_to(path)
        (folder / "sub.stl").mkdir()
        os.utime(folder / "busy.3mf", (time.time() + 3600,) * 2)
        rows = self.ok(client.get("/api/nexprint/inbox"))
        self.assertEqual([row["name"] for row in rows], ["Cube.STL"])
        self.assertNotIn(str(folder), str(rows))
        data = {"inbox_id": rows[0]["id"]}
        api = "/api/nexprint/upload"
        self.assertEqual(client.post(api, data={"inbox_id": "../Cube.STL"}).status_code, 400)
        self.assertEqual(
            client.post(api, data=data, files={"file": ("cube.stl", content)}).status_code, 400
        )
        self.assertEqual(self.ok(client.post(api, data=data))["original"], "Cube.STL")
        self.assertEqual(path.read_bytes(), content)
        os.utime(path, (20, 20))
        self.assertEqual(client.post(api, data=data).status_code, 400)
        path.unlink()
        path.symlink_to(folder / ".secret.stl")
        self.assertEqual(client.post(api, data=data).status_code, 400)
        self.assertEqual(len(store.records("models")), 1)

    def test_nexprint_zip_choice(self):
        client = self.connected()
        stl = (main.ROOT / "samples/axis.stl").read_bytes()
        api = "/api/nexprint/upload"

        def payload(entries):
            src = io.BytesIO()
            with ZipFile(src, "w") as z:
                for n, b in entries:
                    z.writestr(n, b)
            return {"file": ("models.zip", src.getvalue())}

        invalid = [
            ("../outside.stl", stl),
            ("/absolute.stl", stl),
            ("junk.gcode", b"G28"),
            ("__MACOSX/cube.stl", stl),
        ]
        for files in [
            payload(invalid),
            {"file": ("bad.zip", b"corrupt")},
            payload([("broken.stl", b"bad")]),
        ]:
            self.assertEqual(client.post(api, files=files).status_code, 400)
        self.assertEqual(
            self.ok(client.post(api, files=payload(invalid + [("one.stl", stl)])))["title"], "one"
        )
        files = payload([("sub/left.stl", stl), ("right.stl", stl)] + invalid)
        parts = self.ok(client.post(api, files=files))["parts"]
        self.assertEqual([p["name"] for p in parts], ["sub/left.stl", "right.stl"])
        self.assertEqual(len(store.records("models")), 1)
        self.assertEqual(client.post(api, files=files, data={"part": "2"}).status_code, 400)
        row = self.ok(client.post(api, files=files, data={"part": parts[0]["id"]}))
        self.assertEqual(row["original"], "left.stl")
        self.assertEqual(row["meta"]["dimensions"], [20] * 3)
        self.assertFalse(store.records("jobs"))

    def test_search_to_import_without_network(self):
        client = self.connected()
        model = dict(
            provider="catalog",
            id="234",
            title="Test",
            creator="Maker",
            url="https://example.test",
            image="",
            license="CC0",
            files=[dict(id="abc", name="cube.stl")],
        )

        async def download(provider, model_id, file_id, target):
            self.assertEqual((provider, model_id, file_id), ("catalog", "234", "abc"))
            target.write_bytes((main.ROOT / "samples" / "axis.stl").read_bytes())
            return model, "cube.stl"

        search = AsyncMock(return_value=[model])
        detail = AsyncMock(return_value=model)
        with patch.multiple(main.sources, search=search, detail=detail, download_with_detail=download):
            rows = self.ok(client.get("/api/search?provider=catalog&q=cube&page=2"))
            search.assert_awaited_once_with("catalog", "cube", 2)
            self.assertEqual(rows, [model])
            self.assertEqual(self.ok(client.get("/api/detail?provider=catalog&model_id=234")), model)
            imported = self.ok(
                client.post(
                    "/api/import", json={"provider": "catalog", "model_id": "234", "file_id": "abc"}
                )
            )
            self.assertEqual(imported["source_file"], "abc")
            self.assertEqual(imported["creator"], "Maker")
            self.assertEqual(imported["license"], "CC0")
            self.assertEqual(imported["meta"]["dimensions"], [20, 20, 20])

    def test_console_access_and_unchanged_history(self):
        c = self.connected()
        p = self.printer(c)
        route = "/api/printers/" + p["id"] + "/console"
        params = {"revision": p["revision"]}
        self.assertEqual(self.client().get(route, params=params).status_code, 401)
        self.assertEqual(c.post(route, json={}).status_code, 405)
        self.assertEqual(c.get(route, params={"revision": "stale"}).status_code, 409)
        self.device.console.assert_not_awaited()
        self.device.console.return_value = [{"message": "Ready", "kind": "response", "time": 200}]
        result = c.get(route, params=params)
        self.assertEqual(result.headers["cache-control"], "no-store")
        data = self.ok(result)
        self.assertEqual(data["entries"][0]["message"], "Ready")
        params["since"] = data["version"]
        self.assertIsNone(self.ok(c.get(route, params=params))["entries"])
        self.device.console.return_value = []
        self.assertEqual(self.ok(c.get(route, params=params))["entries"], [])
        self.device.control.assert_not_awaited()

    def test_builtin_monitor_has_no_provider_secrets_or_side_effects_from_test(self):
        from app import monitor, vision

        self.enterContext(patch.dict(os.environ, DISCORD_WEBHOOK_URL="", OBICO_ML_URL="", OBICO_FRAME_BASE=""))
        self.enterContext(patch.object(monitor, "Printer", return_value=self.device))
        self.device.status.return_value = dict(state="standby", filename="")
        client = self.connected()
        p = self.printer(client, url="http://192.168.1.4")
        path = "/api/monitor/printers/" + p["id"]
        change = dict(revision=p["revision"], options=dict(
            source="ollama", mode="warn", url="192.168.1.2:11434", model="test-vl", key="secret-only"
        ))
        prior = self.ok(client.put(path, json=change))
        self.assertTrue(prior["has_model_key"])
        change.update(version=prior["vision_version"])
        change["options"].update(source="builtin", mode="pause", threshold=95, interval=30)
        with patch.object(vision, "check", AsyncMock(return_value=("clear", 7, b"x"))):
            result = self.ok(client.post(path + "/test", json=change))
        self.assertIn("No spaghetti detected", result["result"])
        self.device.control.assert_not_awaited()
        self.assertIn("vision_secret", store.get("printers", p["id"]))
        saved = self.ok(client.put(path, json=change))
        self.assertEqual(saved["vision"], vision.Options(
            source="builtin", mode="pause", threshold=95, interval=30
        ).model_dump())
        self.assertNotIn("vision_secret", store.get("printers", p["id"]))
        self.assertFalse(saved["has_model_key"])
        self.assertEqual(self.ok(client.post("/api/monitor/models", json={"source": "builtin"})), [])

    def test_monitor_privacy_edits_and_connection_scope(self):
        from app import monitor, vision
        from tests.test_monitor import HOOK

        self.enterContext(
            patch.dict(os.environ, DISCORD_WEBHOOK_URL="", OBICO_ML_URL="", OBICO_FRAME_BASE="")
        )
        self.enterContext(patch.object(monitor, "Printer", return_value=self.device))
        self.device.status.return_value = dict(state="standby", filename="")
        client = self.connected()
        printer = self.printer(client, url="http://192.168.1.4")
        path = "/api/monitor/printers/" + printer["id"]
        settings = dict(
            mode="pause",
            source="ollama",
            url="192.168.1.2:11434",
            model="test-vl",
            key="secret-local-model-key",
        )
        change = dict(revision=printer["revision"], options=settings)
        self.assertEqual(self.client().put(path, json=change).status_code, 401)
        self.assertEqual(
            client.put(path, json=change, headers={"origin": "https://wrong.test"}).status_code, 403
        )
        self.assertEqual(client.put(path, json=dict(change, revision="old")).status_code, 409)
        for bad in (
            dict(source="chatgpt"),
            dict(url="http://public.test:11434"),
            dict(model="vl:cloud"),
            dict(threshold=1),
            dict(mode="resume"),
            dict(interval=0),
            dict(key="bad secret"),
        ):
            response = client.put(path, json=dict(change, options={**settings, **bad}))
            self.assertIn(response.status_code, (400, 422))
            self.assertNotIn(settings["key"], response.text)
        with patch.object(vision, "check", AsyncMock(return_value=("blob", 98, b"1"))):
            self.assertIn("98%", self.ok(client.post(path + "/test", json=change))["result"])
        self.device.control.assert_not_awaited()
        self.assertNotIn("vision", store.get("printers", printer["id"]))
        saved = self.ok(client.put(path, json=change))
        self.assertTrue(saved["has_model_key"])
        self.assertNotIn("vision_secret", saved)
        self.assertNotIn(settings["key"], json.dumps(store.get("printers", printer["id"])))
        self.assertEqual(saved["vision"]["mode"], "pause")
        self.assertEqual(client.put(path, json=change).status_code, 409)
        self.assertEqual(saved["revision"], printer["revision"])
        other = self.printer(client, url="http://192.168.1.4:7125")
        self.assertEqual(
            client.put(
                "/api/monitor/printers/" + other["id"], json=dict(change, revision=other["revision"])
            ).status_code,
            400,
        )
        with patch.object(vision, "models", AsyncMock(return_value=[])) as listing:
            catalog = dict(source="ollama", printer=printer["id"], url=settings["url"])
            self.ok(client.post("/api/monitor/models", json=catalog))
            self.assertEqual(listing.await_args.args[0].key, settings["key"])
            self.ok(client.post("/api/monitor/models", json=dict(catalog, url="192.168.1.5:11434")))
            self.assertIsNone(listing.await_args.args[0].key)
        hook = "/api/monitor/discord"
        self.assertTrue(self.ok(client.post(hook, json=dict(action="save", webhook=HOOK)))["saved"])
        self.assertEqual(monitor.failure_hook(), HOOK)
        for response in (
            client.get("/api/state"),
            client.get("/api/system/logs"),
            client.get("/api/monitor/alerts"),
            client.post(hook, json=dict(action="unknown", webhook=HOOK)),
        ):
            self.assertNotIn(HOOK, response.text)
            self.assertNotIn(settings["key"], response.text)
        self.ok(client.post(hook, json=dict(action="clear")))
        self.assertFalse(monitor.failure_hook())
        edited = self.printer(client, id=printer["id"], name="Different name", url=printer["url"])
        self.assertEqual(edited["vision"], saved["vision"])
        moved = self.printer(
            client, id=printer["id"], url=printer["url"], snapshot_url="http://192.168.1.6/frame.jpeg"
        )
        self.assertEqual(moved["vision"]["mode"], "off")
        self.assertFalse(moved["has_model_key"])

    def test_chatgpt_login_bound_to_workshop(self):
        client = self.connected()
        endpoint = "/api/monitor/chatgpt/"
        self.assertEqual(self.client().post(endpoint + "start", json={}).status_code, 401)
        self.assertEqual(client.get("/auth/callback").headers["cache-control"], "no-store")
        self.assertIn("auth.openai.com", self.ok(client.post(endpoint + "start", json={}))["url"])
        response = client.post(
            endpoint + "finish", json={"address": "private-return-address", "bogus": True}
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("private-return-address", response.text)
        self.assertEqual(client.get("/api/monitor/alerts").json(), [])
        self.assertNotIn("code_challenge", client.get("/api/state").text)

    def test_configuration_camera_and_control(self):
        client = self.connected()
        token = "printer-test-access"
        printer = self.printer(client, api_key=token)
        self.assertTrue(printer["has_key"])
        self.assertNotIn("api_key", printer)
        self.assertNotIn(token, client.get("/api/state").text)
        endpoint = "/api/printers/" + printer["id"]
        self.assertTrue(self.ok(client.get(endpoint + "/status"))["ready"])
        self.device.camera.return_value = Response(b"test-frame", media_type="image/jpeg")
        self.assertEqual(client.get(endpoint + "/camera?snapshot=true").content, b"test-frame")
        self.device.camera.assert_awaited_once_with(snapshot=True)
        command = {"revision": printer["revision"]}
        for action in ("resume", "cancel", "emergency_stop"):
            request = {**command, "action": action}
            self.assertEqual(client.post(endpoint + "/control", json=request).status_code, 400)
        self.device.control.assert_not_awaited()
        self.ok(client.post(endpoint + "/control", json={**command, "action": "pause"}))
        self.ok(
            client.post(endpoint + "/control", json={**command, "action": "resume", "confirmed": True})
        )
        self.device.control.assert_awaited_with("resume", {})
        same = self.printer(client, id=printer["id"], name="Updated")
        self.assertTrue(same["has_key"])
        self.assertNotEqual(same["revision"], printer["revision"])
        stale = {**command, "action": "cancel", "confirmed": True}
        self.assertEqual(client.post(endpoint + "/control", json=stale).status_code, 400)
        self.assertEqual(self.device.control.await_count, 2)
        changed = self.printer(client, id=printer["id"], url="http://new.invalid")
        self.assertFalse(changed["has_key"])
        self.ok(client.delete(endpoint))
        self.assertEqual(client.get(endpoint + "/status").status_code, 404)

    def test_queue_validation_and_cancel(self):
        async def hold_worker():
            await asyncio.Event().wait()

        self.enterContext(patch.object(main, "worker_loop", hold_worker))
        client = self.connected()
        model = self.sample(client)
        printer = self.printer(client)
        payload = dict(model=model["id"], machine="k1max", printer=printer["id"])
        for override in (
            {"machine": "other"},
            {"machine": "k1"},
            {"options": {"walls": -1}},
            {"rotate": [0, 0, 361]},
            {"options": {"start_gcode": "G28"}},
        ):
            self.assertEqual(client.post("/api/jobs", json={**payload, **override}).status_code, 400)
        job = self.ok(client.post("/api/jobs", json=payload))
        path = "/api/jobs/" + job["id"]
        self.assertEqual(client.get(path + "/download").status_code, 400)
        self.assertEqual(client.delete(path).status_code, 400)
        self.assertEqual(client.delete("/api/models/" + model["id"]).status_code, 400)
        self.assertEqual(self.ok(client.post(path + "/cancel"))["state"], "cancelled")
        self.assertEqual(client.post(path + "/cancel").status_code, 400)
        self.ok(client.delete(path))
        self.assertFalse((main.JOBS / job["id"]).exists())
        self.assertEqual(self.ok(client.get("/api/jobs")), [])

    @unittest.skipUnless(orca.available(), "Set ORCA_BIN for the real worker")
    def test_printer_print_code_snapshot_and_transfer(self):
        c = self.connected()
        p = self.printer(c, api_key="hidden-moonraker")
        printer_id = p["id"]
        route = "/api/printers/" + printer_id + "/gcode"
        default = self.ok(c.get("/api/state"))["default_print_code"]
        source = dict(
            before="M117 Preparing\r\n"
            + default["before"]
            + " MESH_MIN={adaptive_bed_mesh_min[0]},{adaptive_bed_mesh_min[1]} MESH_MAX={adaptive_bed_mesh_max[0]},{adaptive_bed_mesh_max[1]}",
            after="M117 Finishing\nEND_PRINT\nM117 Done",
        )
        body = dict(source, revision=p["revision"])
        self.assertEqual(self.client().put(route, json=body).status_code, 401)
        updated = self.ok(c.put(route, json=body))
        self.assertNotIn("hidden-moonraker", json.dumps(updated))
        self.assertEqual(c.put(route, json=body).status_code, 400)
        self.assertNotIn("\r", updated["print_code"]["before"])
        other = self.printer(c, name="Other", url="http://other.invalid")
        self.assertFalse(other.get("print_code"))
        updated = self.printer(c, id=printer_id, name="Workshop")
        self.assertTrue(updated["has_key"])
        self.assertEqual(updated["print_code"]["after"], source["after"])
        model = self.sample(c)
        args = dict(model=model["id"], machine="k1max", printer=printer_id)
        for override in (
            dict(printer_revision="stale"),
            dict(print_code=source),
            dict(options={"machine_start_gcode": "EXTERNAL"}),
        ):
            self.assertGreaterEqual(c.post("/api/jobs", json={**args, **override}).status_code, 400)
        job = self.wait_for_worker(c, dict(args, printer_revision=updated["revision"]))
        result = job["metrics"]["print_code"]
        self.assertIn("EXTRUDER_TEMP=215 BED_TEMP=60 MESH_MIN=", result["before"])
        self.assertNotIn("{", result["before"])
        self.assertEqual(result["after"], source["after"])
        path = "/api/jobs/" + job["id"]
        code = c.get(path + "/download").content
        self.assertIn(result["before"].encode(), code)
        self.assertIn(result["after"].encode(), code)
        self.assertIn(b"SET_PRINT_STATS_INFO TOTAL_LAYER=100", code)
        project = self.wait_for_worker(c, dict(args, kind="project"))
        with ZipFile(io.BytesIO(c.get("/api/jobs/" + project["id"] + "/project").content)) as z:
            data = json.loads(z.read("Metadata/project_settings.config"))
            self.assertIn(updated["print_code"]["before"], data["machine_start_gcode"])
            self.assertEqual(data["machine_end_gcode"], source["after"])
            self.assertNotIn("; ForgeSlice:", data["machine_start_gcode"])

        def upload(dest):
            return c.post(
                path + "/send",
                json=dict(
                    printer=dest["id"], revision=dest["revision"], request_id="a" * 16, start=False
                ),
            )

        self.assertEqual(upload(other).status_code, 400)
        self.device.upload.assert_not_awaited()
        self.ok(upload(updated))
        self.device.start.assert_not_awaited()
        reset = self.ok(c.put(route, json=dict(default, revision=updated["revision"])))
        self.assertFalse(reset.get("print_code"))
        self.assertEqual(c.get(path + "/download").content, code)
        rejected = upload(reset)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("re-slice", rejected.text)
        self.assertEqual(self.device.upload.await_count, 1)
        fresh = self.wait_for_worker(c, args)
        self.assertNotIn(b"M117 Done", c.get("/api/jobs/" + fresh["id"] + "/download").content)

    def test_send_confirmations_stale_settings_and_retries(self):
        client = self.connected()
        printer = self.printer(client)
        job = store.put("jobs", dict(machine="k1max", state="ready", history=[]))
        path = main.JOBS / job["id"]
        path.mkdir()
        (path / "print.gcode").write_text("; fixture\n")
        endpoint = "/api/jobs/" + job["id"] + "/send"
        body = dict(
            printer=printer["id"],
            revision=printer["revision"],
            request_id="1" * 16,
            start=True,
            profile_checked=True,
            bed_clear=True,
        )
        for patch_data in ({"revision": "old"}, {"bed_clear": False}, {"profile_checked": False}):
            self.assertEqual(client.post(endpoint, json={**body, **patch_data}).status_code, 400)
        self.device.status.return_value = {"ready": False}
        self.assertEqual(client.post(endpoint, json=body).status_code, 400)
        self.device.upload.assert_not_awaited()
        # An upload-only request never issues a start command.
        uploaded = self.ok(client.post(endpoint, json={**body, "start": False, "request_id": "2" * 16}))
        self.assertEqual(uploaded["state"], "uploaded")
        self.device.start.assert_not_awaited()
        self.device.status.return_value = {"ready": True}
        sent = self.ok(client.post(endpoint, json=body))
        self.assertEqual(sent["state"], "started")
        self.device.start.assert_awaited_once_with(sent["filename"], "a" * 64)
        self.assertEqual(client.post(endpoint, json=body).status_code, 400)
        self.assertEqual(self.device.upload.await_count, 2)
        self.device.start.side_effect = ValueError("No response")
        attempt = {**body, "request_id": "3" * 16}
        self.assertEqual(client.post(endpoint, json=attempt).status_code, 400)
        self.assertEqual(client.post(endpoint, json=attempt).status_code, 400)
        self.assertEqual(self.device.start.await_count, 2)
        records = self.ok(client.get("/api/jobs"))[0]["history"]
        self.assertEqual([r["state"] for r in records], ["start unconfirmed", "started", "uploaded"])
        changed = self.printer(client, id=printer["id"], machine="k1")
        incompatible = {**body, "request_id": "4" * 16, "revision": changed["revision"]}
        self.assertEqual(client.post(endpoint, json=incompatible).status_code, 400)
        self.assertEqual(self.device.upload.await_count, 3)

    def test_live_transfer_is_private_nonblocking_and_cleared_on_exit(self):
        client = self.connected()
        printer = self.printer(client, api_key="secret", name="Private printer")
        job = store.put("jobs", dict(machine="k1max", state="ready", history=[]))
        base = "/api/jobs/" + job["id"]
        progress = base + "/transfer-progress"
        payload = dict(printer=printer["id"], revision=printer["revision"], request_id="f" * 16)
        self.assertEqual(self.client().get(progress).status_code, 401)
        self.assertEqual(self.ok(client.get(progress)), {"active": False})
        reading, resume = Event(), Event()

        async def upload(path, filename):
            trace = self.printers.call_args.kwargs["trace"]
            trace.metrics.update(bytes=2048, total=8192, secret="sensitive")
            reading.set()
            await asyncio.to_thread(resume.wait, 10)
            return {"checksum": "a" * 64}

        self.device.upload.side_effect = upload
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(client.post, base + "/send", json=payload)
            try:
                self.assertTrue(reading.wait(5))
                r = client.get(progress)
                self.assertEqual(r.headers["cache-control"], "no-store")
                data = self.ok(r)
                self.assertEqual(
                    data,
                    dict(
                        active=True,
                        mode="upload",
                        stage="Upload",
                        bytes=2048,
                        total=8192,
                        notice="",
                        request_id=payload["request_id"],
                    ),
                )
                self.assertEqual(
                    self.ok(client.get("/api/jobs/other/transfer-progress")), {"active": False}
                )
                self.assertEqual(client.post(base + "/send", json=payload).status_code, 409)
                self.assertFalse(pending.done())
            finally:
                resume.set()
            self.assertEqual(self.ok(pending.result())["state"], "uploaded")
        self.device.upload.assert_awaited_once()
        self.device.start.assert_not_awaited()
        self.assertEqual(self.ok(client.get(progress)), {"active": False})
        self.device.verify_file.side_effect = main.PrinterError("No connection")
        self.assertEqual(client.post(base + "/verify", json=payload).status_code, 400)
        self.assertEqual(self.ok(client.get(progress)), {"active": False})

    def test_direct_lan_preference_and_read_only_check_of_an_existing_upload(self):
        client = self.connected()
        host = "http://192.168.1.50"
        old = self.printer(client, url=host)
        direct = self.printer(client, url=host + ":7125", name="Direct")
        unrelated = self.printer(client, url="http://192.168.1.51:7125")
        named = self.printer(client, url="http://device.local")
        choices = {p["id"]: p for p in self.ok(client.get("/api/state"))["printers"]}
        self.assertEqual(choices[old["id"]]["direct"], direct["id"])
        self.assertEqual(choices[direct["id"]]["route"], "LAN IP")
        self.assertEqual(choices[direct["id"]]["port"], 7125)
        self.assertIsNone(choices[named["id"]]["direct"])
        self.assertEqual(choices[named["id"]]["route"], "Hostname")
        for extra in (
            {"api_key": "key"},
            {"print_code": {"start": "G28"}},
            {"url": host + "/sub"},
            {"url": host.replace("http:", "https:")},
            {"machine": "k1"},
        ):
            self.assertIsNone(main.direct_peer(old | extra, [direct]))
        self.assertIsNone(main.direct_peer(old, [direct, direct]))
        # v0.6.14 history has no saved revision or diagnostic reference.
        event = {
            "printer": old["id"],
            "state": "start blocked",
            "request_id": "a" * 16,
            "filename": "ForgeSlice-12345-abc.gcode",
        }
        job = store.put("jobs", dict(state="ready", machine="k1max", history=[event]))
        path = "/api/jobs/" + job["id"] + "/verify"
        body = dict(printer=direct["id"], revision=direct["revision"], request_id=event["request_id"])
        self.assertEqual(self.client().post(path, json=body).status_code, 401)
        for bad in (
            {"printer": unrelated["id"], "revision": unrelated["revision"]},
            {"request_id": "0" * 16},
            {"revision": "stale"},
            {"filename": "arbitrary.gcode"},
            {"start": True},
        ):
            self.assertGreaterEqual(client.post(path, json=body | bad).status_code, 400)
        self.device.verify_file.assert_not_awaited()
        result = self.ok(client.post(path, json=body))
        self.assertTrue(result["verified"])
        self.assertEqual(self.printers.call_args.args[0]["url"], host + ":7125")
        self.device.verify_file.assert_awaited_once_with(
            main.JOBS / job["id"] / "print.gcode", event["filename"]
        )
        self.assertEqual(store.get("jobs", job["id"]), job)
        for bad in ({"revision": "changed"}, {"state": "start unconfirmed"}, {"state": "started"}):
            store.put("jobs", job | {"history": [event | bad]})
            self.assertEqual(client.post(path, json=body).status_code, 400)
        self.device.upload.assert_not_awaited()
        self.device.start.assert_not_awaited()
        self.device.control.assert_not_awaited()

    def test_bug_logs_are_bounded_authenticated_and_exclude_free_text(self):
        client = self.connected()
        guest = self.client()
        url = "/api/system/logs"
        for method in ("get", "delete", "post"):
            self.assertEqual(getattr(guest, method)(url).status_code, 401)
        self.assertEqual(client.post(url, json={"reason": "secret"}).status_code, 422)
        self.assertEqual(
            client.post(url, json={"reason": "Script error", "url": "secret"}).status_code, 422
        )
        with patch.object(main.buglog, "LIMIT", 3):
            for line in range(4):
                self.ok(client.post(url, json={"reason": "Script error", "line": line}))
            printer = self.printer(client, name="Secret printer", api_key="secret-api-key")
            job = store.put("jobs", dict(machine="k1max", state="ready", history=[]))
            self.device.upload.side_effect = main.PrinterError(
                "secret file.gcode and secret-api-key", reason="HTTP", status=413
            )
            request_id = "9" * 16
            res = client.post(
                "/api/jobs/" + job["id"] + "/send",
                json={
                    "request_id": request_id,
                    "printer": printer["id"],
                    "revision": printer["revision"],
                },
            )
            self.assertEqual(res.status_code, 400)
            response = client.get(url)
            self.assertEqual(response.headers["cache-control"], "no-store")
            events = self.ok(response)["events"]
            self.assertEqual(len(events), 3)
            self.assertEqual([e["line"] for e in events[1:]], [3, 2])
            self.assertEqual((events[0]["stage"], events[0]["status"]), ("Upload", 413))
            self.assertEqual(events[0]["ref"], store.get("jobs", job["id"])["history"][0]["ref"])
            for private in ("secret", "printer.invalid", ".gcode", job["id"], request_id, printer["id"]):
                self.assertNotIn(private, response.text.lower())
        self.ok(client.delete(url))
        self.assertFalse(self.ok(client.get(url))["events"])
        self.assertTrue(store.get("jobs", job["id"])["history"])

    def test_transfer_errors_identify_the_stage_and_persist_in_job_history(self):
        client = self.connected()
        printer = self.printer(client)
        job = store.put("jobs", dict(machine="k1max", state="ready", history=[]))
        endpoint = "/api/jobs/" + job["id"] + "/send"
        payload = dict(
            printer=printer["id"], revision=printer["revision"], start=True,
            bed_clear=True, profile_checked=True, request_id="a" * 16,
        )
        self.device.status.return_value = {"ready": False, "message": "Moonraker access denied."}
        error = client.post(endpoint, json=payload)
        self.assertIn("before upload. Moonraker access denied", error.json()["detail"])
        self.device.upload.assert_not_awaited()
        self.device.status.return_value = {"ready": True}
        for digit, method, exc, state in (
            ("1", self.device.upload, main.PrinterError("Timeout"), "upload unconfirmed"),
            ("2", self.device.start, main.StartBlocked("G-code verification failed."), "start blocked"),
            ("3", self.device.start, main.PrinterError("Lost reply"), "start unconfirmed"),
        ):
            request = {**payload, "request_id": digit * 16}
            method.side_effect = exc
            response = client.post(endpoint, json=request)
            method.side_effect = None
            self.assertEqual(response.status_code, 400)
            event = self.ok(client.get("/api/jobs"))[0]["history"][0]
            self.assertEqual(event["state"], state)
            self.assertEqual(event["detail"], response.json()["detail"])
            self.assertIn(str(exc), event["detail"])
            self.assertIn("Print start unconfirmed" if digit == "3" else "no start command", event["detail"])
            self.assertIn("Already submitted", client.post(endpoint, json=request).json()["detail"])
        self.assertEqual(self.device.upload.await_count, 3)
        self.assertEqual(self.device.start.await_count, 2)

    def test_transfer_usage_guard(self):
        client = self.connected()
        for failed in (True, False):
            event = {"request_id": "token", "state": "started"}
            job = store.put("jobs", {"state": "ready", "history": [event]})
            endpoint = "/api/jobs/" + job["id"] + "/usage"
            body = {"confirmed": True, "grams": 14.13, "transfer": "token", "spool": 72}
            use = AsyncMock(return_value={"remaining": 100.5})
            if failed:
                use.side_effect = ValueError("Lost connection after sending")
            with (
                patch.object(main.spools, "enabled", return_value=True),
                patch.object(main.spools, "use", use),
            ):
                self.assertEqual(
                    client.post(endpoint, json={**body, "confirmed": False}).status_code, 400
                )
                self.assertEqual(
                    client.post(endpoint, json={**body, "transfer": "none"}).status_code, 400
                )
                use.assert_not_awaited()
                self.assertEqual(client.post(endpoint, json=body).status_code, 400 if failed else 200)
                self.assertEqual(client.post(endpoint, json=body).status_code, 400)
                use.assert_awaited_once_with(72, 14.13)
                status = store.get("jobs", job["id"])["history"][0]["usage"]["status"]
                self.assertEqual(status, "unconfirmed" if failed else "recorded")

    def test_thumbnail_needs_login(self):
        client = self.connected()
        stl = (main.ROOT / "samples" / "comb.stl").read_bytes()
        model = self.ok(client.post("/api/upload", files={"file": ("clip.stl", stl)}))
        result = client.get(model["image"])
        self.assertEqual(result.headers["content-type"], "image/webp")
        self.assertTrue(result.content.startswith(b"RIFF"))
        self.ok(client.post("/api/logout"))
        self.assertEqual(client.get(model["image"]).status_code, 401)

    def wait_for_worker(self, client, payload):
        job = self.ok(client.post("/api/jobs", json=payload))
        end = time.monotonic() + 120
        while job["state"] in ("queued", "slicing") and time.monotonic() < end:
            time.sleep(0.1)
            job = next(row for row in self.ok(client.get("/api/jobs")) if row["id"] == job["id"])
        self.assertEqual(job["state"], "ready", job)
        self.assertEqual(job["progress"], 100)
        return job

    @unittest.skipUnless(orca.available(), "Set ORCA_BIN to enable the real Orca worker test")
    def test_selected_3mf_plate_sliced_with_server_profiles(self):
        # Two tetrahedron instances of different sizes on separate plates. An
        # embedded print file and profile must have no effect on the new slice.
        src = io.BytesIO()
        with ZipFile(src, "w") as z:
            z.writestr(
                "3D/3dmodel.model",
                """<model unit="millimeter">
            <resources><object id="1"><mesh><vertices>
                <vertex x="0" y="0" z="0"/><vertex x="20" y="0" z="0"/>
                <vertex x="0" y="20" z="0"/><vertex x="0" y="0" z="10"/>
            </vertices><triangles>
                <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>
                <triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/>
            </triangles></mesh></object></resources><build>
                <item objectid="1"/>
                <item objectid="1" transform="1 0 0 0 1 0 0 0 0.5 390 0 0"/>
            </build></model>""",
            )
            z.writestr(
                "Metadata/model_settings.config",
                "<config>"
                + "".join(
                    f'<plate><metadata key="plater_id" value="{i + 1}"/><model_instance>'
                    '<metadata key="object_id" value="1"/>'
                    f'<metadata key="instance_id" value="{i}"/></model_instance></plate>'
                    for i in range(2)
                )
                + "</config>",
            )
            z.writestr("Metadata/project_settings.config", '{"machine_start_gcode":"EMBEDDED"}')
            z.writestr("Metadata/plate_2.gcode", "; EMBEDDED")
        client = self.connected()
        result = client.post("/api/upload", files={"file": ("two.3mf", src.getvalue())})
        model = self.ok(result)
        self.assertEqual([p["id"] for p in model["meta"]["plates"]], ["1", "2"])
        job = self.wait_for_worker(client, {"model": model["id"], "machine": "k1c", "plate": "2"})
        self.assertGreater(job["metrics"]["layers"], 15)
        self.assertLessEqual(job["metrics"]["layers"], 25)
        output = client.get("/api/jobs/" + job["id"] + "/download").content
        self.assertIn(b"START_PRINT EXTRUDER_TEMP=", output)
        # Orca may drop the very tip of the tetrahedron. The reported layer
        # count on the printer must match the actual printable layers.
        self.assertIn(f"SET_PRINT_STATS_INFO TOTAL_LAYER={job['metrics']['layers']}\n".encode(), output)
        self.assertNotIn(b"EMBEDDED", output)
        self.printers.assert_not_called()

    @unittest.skipUnless(orca.available(), "Set ORCA_BIN to enable the real Orca worker test")
    def test_real_worker_preview_and_transfer(self):
        client = self.connected()
        self.assertTrue(self.ok(client.get("/api/state"))["slicer"])
        printer = self.printer(client)
        model = self.sample(client)
        job = self.wait_for_worker(
            client,
            {
                "model": model["id"],
                "printer": printer["id"],
                "machine": "k1max",
                "scale": 0.5,
                "rotate": [0, 0, 90],
                "plate": "1",
            },
        )
        metrics = job["metrics"]
        self.assertEqual(metrics["layers"], 50)
        for key in ("time_seconds", "grams", "filament_mm"):
            self.assertGreater(metrics[key], 0)
        endpoint = "/api/jobs/" + job["id"]
        original = client.get(endpoint + "/download").content
        preview = client.get(endpoint + "/toolpaths")
        self.assertEqual(preview.status_code, 200)
        self.assertIn("no-store", preview.headers["cache-control"])
        self.assertEqual(preview.headers["content-type"], "application/octet-stream")
        header = struct.unpack_from("<102f", preview.content)
        self.assertEqual(header[:2], (50, 0))
        self.assertEqual(len(preview.content), 102 * 4 + header[-1] * 24)
        for n in (0, 24, 49):
            layer = self.ok(client.get(endpoint + f"/layer?n={n}"))
            self.assertAlmostEqual(layer["z"], (n + 1) * 0.2)
            self.assertGreater(len(layer["segments"]), 0)
            self.assertAlmostEqual(header[2 + n * 2], layer["z"], places=5)
            self.assertEqual(header[3 + n * 2] - header[1 + n * 2], len(layer["segments"]))
        self.assertEqual(client.get(endpoint + "/layer?n=50").status_code, 400)
        result = client.get(endpoint + "/download").content
        self.assertEqual(original, result)
        self.assertIn(b"START_PRINT EXTRUDER_TEMP=", result)
        self.assertIn(b"END_PRINT", result)
        self.device.upload.assert_not_awaited()
        digest = hashlib.sha256(result).hexdigest()
        self.device.upload.return_value = {"checksum": digest}
        sent = self.ok(
            client.post(
                endpoint + "/send",
                json={
                    "printer": printer["id"],
                    "revision": printer["revision"],
                    "request_id": "0" * 32,
                    "profile_checked": True,
                    "bed_clear": True,
                    "start": True,
                },
            )
        )
        self.device.start.assert_awaited_once_with(sent["filename"], digest)
        self.assertEqual(self.device.upload.await_args.args[0].read_bytes(), result)


if __name__ == "__main__":
    unittest.main()
