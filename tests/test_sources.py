"""Offline integration tests for source adapters. Do not contact live catalogs in CI."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from app import sources as s
from app import thumbnails


class Sources(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        s._tree_cache.clear()
        self.addCleanup(s._tree_cache.clear)
        env = patch.dict(
            os.environ,
            {
                "FORGESLICE_CATALOG_PROXY": "",
                "MANYFOLD_URL": "http://manyfold:3214",
                "MANYFOLD_TOKEN": "",
                "MANYFOLD_CLIENT_ID": "test",
                "MANYFOLD_CLIENT_SECRET": "test-secret",
                "THINGIVERSE_TOKEN": "test-token",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "download"

    def intercept(self, handler):
        original = httpx.AsyncClient
        client = patch.object(
            s.httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw)
        )
        client.start()
        self.addCleanup(client.stop)

    async def test_featured_printables_and_thingiverse(self):
        def handler(r):
            if r.url.host == "api.printables.com":
                self.assertNotIn("Authorization", r.headers)
                body = json.loads(r.content)
                self.assertIn("featured: true", body["query"])
                self.assertIn("ordering: latest", body["query"])
                self.assertEqual(body["variables"]["limit"], s.PAGE)
                model = {"id": "33", "name": "Stacking tray", "user": {"publicUsername": "Maker"}}
                rows = [model, {**model, "premium": True, "id": "44"}, model, None, {"id": "5"}]
                return httpx.Response(200, json={"data": {"searchPrints2": {"items": rows}}})
            self.assertEqual(r.url.host, "api.thingiverse.com")
            self.assertEqual(r.url.path, "/featured/")
            self.assertEqual(r.headers["authorization"], "Bearer test-token")
            return httpx.Response(
                200,
                json=[
                    {"thing": {"id": 77, "name": "Organizer", "description": "private detail"}},
                    {"id": 23, "name": "Demo", "thumbnail": "https://example.com/image.jpg"},
                    {"id": 39, "name": "Test", "is_nsfw": True},
                    {"id": 7, "name": "Hidden", "is_private": True},
                    {"id": "../45", "name": "Unsafe"},
                ],
            )

        self.intercept(handler)
        source = await s.featured("printables")
        self.assertEqual([m["id"] for m in source], ["33"])
        self.assertEqual(source[0]["creator"], "Maker")
        things = await s.featured("thingiverse")
        self.assertEqual([m["id"] for m in things], ["77", "23"])
        self.assertNotIn("description", things[0])
        self.assertEqual(things[1]["image"], "")
        with patch.dict(os.environ, {"THINGIVERSE_TOKEN": ""}):
            with self.assertRaises(s.SourceError):
                await s.featured("thingiverse")
        with self.assertRaises(s.SourceError):
            await s.featured("nexprint")

    async def test_featured_github_is_curated_metadata(self):
        def handler(r):
            self.assertEqual(r.url.host, "api.github.com")
            self.assertNotIn("Authorization", r.headers)
            if "/nasa/" not in r.url.path:
                return httpx.Response(429)
            files = ["Moon - Tycho.stl", "Unknown.stl", "image.jpg"]
            tree = [
                {"path": "3D Printing/Moon/" + f, "sha": "a" * 40, "mode": "100644", "size": 400}
                for f in files
            ]
            return httpx.Response(200, json={"sha": "b" * 40, "tree": tree})

        self.intercept(handler)
        items = await s.featured("github")
        self.assertEqual([card["title"] for card in items], ["Moon - Tycho"])
        self.assertNotIn("files", items[0])
        detail = await s.detail("github", items[0]["id"])
        self.assertEqual(detail["files"][0]["id"], "a" * 40)

    def test_public_settings(self):
        data = json.dumps(s.providers())
        self.assertNotIn("test-token", data)
        self.assertNotIn("test-secret", data)
        with patch.dict(os.environ, {"THINGIVERSE_TOKEN": "", "MANYFOLD_URL": ""}):
            self.assertEqual(
                {"printables", "commons", "github", "nexprint"},
                {i["id"] for i in s.providers() if i["enabled"]},
            )

    async def test_nexprint_uses_browser_only(self):
        self.assertTrue(next(p for p in s.providers() if p["id"] == "nexprint")["browser"])
        self.intercept(lambda req: self.fail("No server request to Nexprint is expected"))
        with self.assertRaisesRegex(s.SourceError, "Open Nexprint"):
            await s.search("nexprint", "stand")
        with self.assertRaisesRegex(s.SourceError, "Open Nexprint"):
            await s.detail("nexprint", "G6809973")
        with self.assertRaisesRegex(s.SourceError, "Open Nexprint"):
            await s.download("nexprint", "G6809973", "1", self.target)

    def test_extract_ids_only(self):
        links = {
            "https://www.printables.com/en/model/3161-3d-benchy/files?query=ignored": (
                "printables",
                "3161",
            ),
            "https://www.thingiverse.com/thing:5678/files": ("thingiverse", "5678"),
            "https://commons.wikimedia.org/wiki/File:Gear%20cube.stl": ("commons", "File:Gear cube.stl"),
            "https://commons.wikimedia.org/?curid=44": ("commons", "44"),
            "http://manyfold:3214/models/abc-123": ("manyfold", "abc-123"),
        }
        for url, identifier in links.items():
            self.assertEqual(s.parse_link(url), identifier)
        for url in (
            "https://www.printables.com.evil.example/model/3161",
            "https://printables.com@evil.example/model/7",
            "http://manyfold:3214/models/..%2fadmin",
            "http://localhost/model/123",
            "file:///etc/passwd",
            "https://thingiverse.com/thing:1234?query=\\test",
        ):
            with self.assertRaises(s.SourceError):
                s.parse_link(url)

    async def test_printables_paging_files_and_cdn(self):
        item = {
            "name": "Bracket",
            "id": "71",
            "user": {"publicUsername": "Ada"},
            "premium": False,
            "image": {"filePath": "media/prints/71/c/bracket.jpg"},
            "license": {"name": "CC0"},
            "stls": [
                {"id": "9", "name": "cover.3MF", "fileSize": 3},
                {"id": "10", "name": "bad.gcode", "fileSize": 50},
            ],
        }

        def handler(r):
            if r.url.host == "files.printables.com":
                self.assertNotIn("Authorization", r.headers)
                return httpx.Response(200, content=b"abc")
            self.assertEqual(str(r.url), s.PRINTABLES)
            body = json.loads(r.content)
            if "searchPrints2" in body["query"]:
                self.assertEqual(body["variables"], {"q": "K1", "limit": s.PAGE, "offset": s.PAGE})
                data = {"searchPrints2": {"items": [item, {**item, "premium": True}]}}
            elif "getDownloadLink" in body["query"]:
                self.assertEqual(body["variables"], {"model": "71", "id": "9"})
                data = {
                    "getDownloadLink": {"ok": True, "output": {"link": "https://files.printables.com/9"}}
                }
            else:
                data = {"print": item}
            return httpx.Response(200, json={"data": data})

        self.intercept(handler)
        results = await s.search("printables", "K1", 2)
        self.assertEqual(len(results), 1)
        self.assertIn("/thumbs/inside/640x480/jpg/bracket.webp", results[0]["image"])
        self.assertEqual(results[0]["license"], "CC0")
        card, name = await s.download_with_detail("printables", "71", "9", self.target)
        self.assertEqual(card["files"], [{"name": "cover.3MF", "id": "9", "size": 3}])
        self.assertEqual(name, "cover.3MF")
        self.assertEqual(self.target.read_bytes(), b"abc")
        with self.assertRaises(s.SourceError):
            await s.download("printables", "71", "10", self.target)

    async def test_printables_verification_stops(self):
        def handler(r):
            query = json.loads(r.content)["query"]
            data = (
                {"getDownloadLink": {"ok": False, "output": None}}
                if "getDownloadLink" in query
                else {"print": {"id": "1", "name": "Box", "stls": [{"id": "9", "name": "box.stl"}]}}
            )
            return httpx.Response(200, json={"data": data})

        self.intercept(handler)
        with self.assertRaisesRegex(s.SourceError, "verification"):
            await s.download("printables", "1", "9", self.target)
        self.assertFalse(self.target.exists())

    async def test_wikimedia(self):
        def handler(r):
            if r.url.host == "upload.wikimedia.org":
                return httpx.Response(200, content=b"solid object")
            info = {
                "size": 12,
                "thumburl": "https://thumb.wikimedia.org/box.png?utm_source=api",
                "url": "https://upload.wikimedia.org/box.stl",
                "extmetadata": {
                    "Artist": {"value": "<a>A &amp; B</a>"},
                    "LicenseShortName": {"value": "CC0"},
                },
            }
            page = {"pageid": 111, "ns": 6, "title": "File:Box.stl", "imageinfo": [info]}
            return httpx.Response(200, json={"query": {"pages": [page]}})

        self.intercept(handler)
        card = (await s.search("commons", "box"))[0]
        self.assertEqual(card["creator"], "A & B")
        self.assertEqual(card["image"], "https://thumb.wikimedia.org/box.png")
        self.assertEqual(await s.download("commons", "111", "111", self.target), "Box.stl")
        self.assertEqual(self.target.read_bytes(), b"solid object")

    async def test_thingiverse_never_forwards_bearer_token(self):
        def handler(r):
            if r.url.host == "cdn.thingiverse.com":
                self.assertNotIn("Authorization", r.headers)
                return httpx.Response(200, content=b"model")
            self.assertEqual(r.headers["Authorization"], "Bearer test-token")
            if r.url.path == "/files/7/download":
                return httpx.Response(302, headers={"Location": "https://cdn.thingiverse.com/item.stl"})
            if r.url.path.endswith("/files"):
                return httpx.Response(200, json=[{"name": "part.stl", "size": 5, "id": 7}])
            card = {"name": "Part", "creator": {"name": "Test"}, "id": 42}
            if r.url.path.startswith("/search/"):
                return httpx.Response(200, json={"hits": [card]})
            return httpx.Response(200, json=card)

        self.intercept(handler)
        self.assertEqual((await s.search("thingiverse", "part 1"))[0]["creator"], "Test")
        self.assertEqual(await s.download("thingiverse", "42", "7", self.target), "part.stl")
        self.assertEqual(self.target.read_bytes(), b"model")

    async def test_manyfold_browse_pages_and_grants(self):
        grants = []
        self.enterContext(patch.object(s, "_mf_token", None))

        def handler(r):
            self.assertEqual(r.url.host, "manyfold")
            if r.url.path == "/oauth/token":
                self.assertIn(b"scope=read", r.content)
                grants.append(r)
                return httpx.Response(200, json={"access_token": "read-only", "expires_in": 300})
            self.assertEqual(r.headers["Authorization"], "Bearer read-only")
            self.assertEqual(r.url.path, "/models")
            self.assertEqual(list(r.url.params), ["page"])
            number = r.url.params["page"]
            response = {
                "member": [None, {}, {"@id": "/models/model-" + number, "name": "Box " + number}],
                "totalItems": 2,
                "view": {"next": "https://other.invalid/ignored"} if number == "1" else {},
            }
            return httpx.Response(200, json=response)

        self.intercept(handler)
        first = await s.manyfold_page(1, "library-a")
        self.assertEqual(first["total"], 2)
        self.assertEqual([m["id"] for m in first["items"]], ["model-1"])
        self.assertTrue(first["more"])
        second = await s.manyfold_page(2, "library-a")
        self.assertEqual(second["items"][0]["title"], "Box 2")
        self.assertFalse(second["more"])
        self.assertEqual(len(grants), 1)
        await s.manyfold_page(1, "library-b")
        self.assertEqual(len(grants), 2)
        for bad in (0, -1, 10001):
            with self.assertRaises(s.SourceError):
                await s.manyfold_page(bad, "library-a")

    async def test_manyfold_cover_uses_only_small_local_photos(self):
        buf = io.BytesIO()
        Image.new("RGB", (500, 100)).save(buf, format="PNG")
        base = "/models/key"
        photo = base + "/model_files/photo"
        raw = base + "/raw/cover.png"
        model = {
            "@id": base,
            "preview_file": {"@id": photo},
            "hasPart": [
                {"@id": base + "/model_files/model", "encodingFormat": "model/stl"},
                {"@id": base + "/model_files/other", "encodingFormat": "image/jpeg"},
                {"@id": photo, "encodingFormat": "image/png"},
            ],
        }
        part = {"contentUrl": raw, "contentSize": len(buf.getvalue())}
        downloads = []

        def handler(r):
            self.assertEqual(r.url.host, "manyfold")
            if r.url.path == "/oauth/token":
                return httpx.Response(200, json={"access_token": "read-only"})
            self.assertEqual(r.headers["Authorization"], "Bearer read-only")
            if r.url.path == raw:
                downloads.append(r)
                return httpx.Response(200, content=buf.getvalue(), headers={"Content-Type": "image/png"})
            self.assertIn(r.url.path, (base, photo))
            return httpx.Response(200, json=model if r.url.path == base else part)

        self.intercept(handler)
        data = await s.manyfold_cover("key", "test")
        with Image.open(io.BytesIO(thumbnails.cover(data))) as img:
            self.assertEqual(img.format, "WEBP")
            self.assertEqual(img.width, 384)
        self.assertIsNone(thumbnails.cover(b"not an image"))
        part["contentUrl"] = "https://other.invalid" + raw
        with self.assertRaises(s.SourceError):
            await s.manyfold_cover("key", "test")
        part.update(contentUrl=raw, contentSize=4194305)
        self.assertIsNone(await s.manyfold_cover("key", "test"))
        part["contentSize"] = 1
        model["sensitive"] = True
        self.assertIsNone(await s.manyfold_cover("key", "test"))
        model.update(sensitive=False, hasPart=model["hasPart"][:1])
        self.assertIsNone(await s.manyfold_cover("key", "test"))
        self.assertEqual(len(downloads), 1)

    async def test_manyfold_local_origin_only(self):
        content_url = "http://manyfold:3214/models/z1/raw/fixture.stl"

        def handler(r):
            self.assertEqual(r.url.host, "manyfold")
            if r.url.path == "/oauth/token":
                self.assertIn(b"scope=read", r.content)
                return httpx.Response(200, json={"access_token": "test-access"})
            self.assertEqual(r.headers.get("Authorization"), "Bearer test-access")
            if r.url.path.endswith(".stl"):
                return httpx.Response(200, content=b"part")
            self.assertEqual(r.headers.get("Accept"), "application/vnd.manyfold.v0+json")
            card = {
                "@id": "/models/z1",
                "name": "Fixture",
                "spdx:license": {"licenseId": "CC0-1.0"},
                "hasPart": [
                    {
                        "@id": "/models/z1/model_files/AfG",
                        "name": "Fixture",
                        "encodingFormat": "model/stl",
                    }
                ],
            }
            if r.url.path == "/models":
                self.assertEqual(r.url.params["q"], "fixture")
                return httpx.Response(200, json={"member": [card]})
            if r.url.path.endswith("/AfG"):
                return httpx.Response(200, json={"contentUrl": content_url})
            return httpx.Response(200, json=card)

        self.intercept(handler)
        self.assertEqual((await s.search("manyfold", "fixture"))[0]["id"], "z1")
        self.assertEqual(await s.download("manyfold", "z1", "AfG", self.target), "Fixture.stl")
        self.assertEqual(self.target.read_bytes(), b"part")
        for content_url in (
            "http://other:3214/models/z1/raw/thing.stl",
            "/models/z1/raw/..%2fadmin",
            "/admin",
        ):
            with self.assertRaises(s.SourceError):
                await s.download("manyfold", "z1", "AfG", self.target)

    async def test_github_inventory_pinned_and_checked(self):
        repo = next(iter(s.REPOS))
        payload = b"vertex"
        digest = hashlib.sha1(b"blob 6\0vertex", usedforsecurity=False).hexdigest()
        tree_reads = []

        def handler(r):
            if r.url.host == "raw.githubusercontent.com":
                self.assertIn("f" * 40, r.url.path)
                return httpx.Response(200, content=payload)
            tree_reads.append(r.url.path)
            if repo not in r.url.path:
                return httpx.Response(429)
            return httpx.Response(
                200,
                json={
                    "sha": "f" * 40,
                    "tree": [
                        {"mode": "100644", "path": "K1 hinge/Bracket.stl", "size": 6, "sha": digest}
                    ],
                },
            )

        self.intercept(handler)
        card = (await s.search("github", "k1 bracket"))[0]
        self.assertEqual(s.parse_link(card["url"]), ("github", card["id"]))
        self.assertEqual(await s.download("github", card["id"], digest, self.target), "Bracket.stl")
        payload = b"broken"
        with self.assertRaisesRegex(s.SourceError, "match GitHub"):
            await s.download("github", card["id"], digest, self.target)
        self.assertEqual(self.target.read_bytes(), b"vertex")
        self.assertEqual(sum(repo in u for u in tree_reads), 1)

    async def test_oversize_and_redirects_leave_no_files(self):
        calls = []

        def handler(r):
            calls.append(r.url.host)
            return response

        self.intercept(handler)
        file = {"size": 0}
        with patch.object(s, "MAX_FILE", 10):
            async with s._session("printables", 2) as client:
                for response in (
                    httpx.Response(302, headers={"Location": "https://127.0.0.1/file"}),
                    httpx.Response(200, headers={"content-length": "100"}),
                    httpx.Response(200, content=b"123456789012", headers={"content-length": "9"}),
                    httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>"),
                ):
                    with self.assertRaises(s.SourceError):
                        await s._transfer(
                            client, "printables", "https://files.printables.com/a", {}, file, self.target
                        )
                    self.assertFalse(list(self.target.parent.iterdir()))
        self.assertEqual(calls, ["files.printables.com"] * 4)

    async def test_catalog_proxy_never_used_for_private_library(self):
        original = httpx.AsyncClient
        proxies = []

        def inspect(**kw):
            self.assertFalse(kw["trust_env"])
            proxies.append(kw.pop("proxy"))
            return original(transport=httpx.MockTransport(lambda r: httpx.Response(200)), **kw)

        with patch.dict(os.environ, {"FORGESLICE_CATALOG_PROXY": "http://proxy:3128"}):
            with patch.object(s.httpx, "AsyncClient", inspect):
                for source in ("manyfold", "printables"):
                    async with s._session(source, 1):
                        pass
        self.assertEqual(proxies, [None, "http://proxy:3128"])

    async def test_catalog_failure_messages_are_safe(self):
        self.intercept(lambda r: response)
        for response, expected in (
            (httpx.Response(401, text="test-token"), "requires access"),
            (httpx.Response(429), "rate limiting"),
            (httpx.Response(200, text="bad data"), "unexpected response"),
        ):
            with self.assertRaisesRegex(s.SourceError, expected) as error:
                await s.search("thingiverse", "bracket")
            self.assertNotIn("test-token", str(error.exception))

    async def test_host_and_model_validation(self):
        for url in (
            "https://files.printables.com@localhost/",
            "https://localhost@files.printables.com/",
            "http://files.printables.com/",
            "https://files.printables.com:9999/",
            "https://files.printables.com.bad.test/",
        ):
            with self.assertRaises(s.SourceError):
                s._public_url(url, s._CDN["printables"])
        self.intercept(lambda r: self.fail("No network requests expected."))
        for p in s.providers():
            with self.assertRaises(s.SourceError):
                await s.detail(p["id"], "")
        with self.assertRaises(s.SourceError):
            await s.search("unknown", "anything")
        with self.assertRaises(s.SourceError):
            await s.detail("manyfold", "../secrets")
        with self.assertRaises(s.SourceError):
            await s.detail("thingiverse", "1?something")


if __name__ == "__main__":
    unittest.main()
