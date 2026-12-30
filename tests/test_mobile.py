"""Phone-sized Chromium or WebKit to OrcaSlicer and a local Moonraker simulator."""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

from PIL import Image

from app import __version__, orca
from app.updates import installed as orca_version

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]


def local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(sync_playwright and orca.available(), "Install Chromium, Playwright and OrcaSlicer")
class Mobile(unittest.TestCase):
    def start(self, port, path, *args):
        process = subprocess.Popen(
            [sys.executable, "-m", *args],
            env=self.env,
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        url = f"http://127.0.0.1:{port}"
        for attempt in range(100):
            if process.poll() is not None:
                self.fail("Server startup failed: " + args[0])
            try:
                with urlopen(url + path, timeout=0.5) as res:
                    if res.status == 200:
                        return url
            except OSError:
                time.sleep(0.1)
        self.fail("Server took too long to start.")

    def setUp(self):
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        webkit = os.getenv("FORGE_TEST_BROWSER") == "webkit"
        browser_type = pw.webkit if webkit else pw.chromium
        exe = os.getenv("WEBKIT_BIN" if webkit else "CHROMIUM_BIN") or browser_type.executable_path
        if not Path(exe).exists():
            self.skipTest("Install Playwright " + browser_type.name)
        browser = browser_type.launch(
            executable_path=exe,
            args=[]
            if webkit
            else ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        self.addCleanup(browser.close)
        folder = self.enterContext(tempfile.TemporaryDirectory())
        allowed = ("PATH", "ORCA_BIN", "HOME", "LD_LIBRARY_PATH", "TMPDIR", "LANG", "PYTHONPATH")
        self.env = {k: os.environ[k] for k in allowed if k in os.environ}
        self.env.update(FORGESLICE_DATA=folder, FORGESLICE_PASSWORD="local-forge-test")
        if self._testMethodName.startswith("test_password_"):
            self.env.pop("FORGESLICE_PASSWORD")
            if self._testMethodName == "test_password_upgrade":
                (Path(folder) / "access-key").write_text("previous-installation-key")
        if self._testMethodName == "test_nexprint_inbox":
            self.env["NEXPRINT_INBOX"] = self.enterContext(tempfile.TemporaryDirectory())
        app_port = local_port()
        self.url = self.start(app_port, "/health", "uvicorn", "app.main:app", "--port", str(app_port))
        self.p = p = browser.new_page(
            viewport={"width": 390, "height": 844},
            has_touch=True,
            is_mobile=True,
            # Intercepted catalog fixtures must be isolated from the PWA fetch handler.
            service_workers="block"
            if self._testMethodName.startswith(
                (
                    "test_plugin_",
                    "test_jobs_refresh",
                    "test_jobs_slice_warnings",
                    "test_phone_transfer_",
                    "test_partial_search",
                    "test_nexprint",
                    "test_featured",
                    "test_manyfold_library",
                    "test_console_live",
                    "test_monitor_phone",
                    "test_live_fullscreen",
                )
            )
            else "allow",
        )
        self.addCleanup(p.close)
        self.errors = []
        p.on("pageerror", lambda err: self.errors.append(str(err)))
        self.pending = set()
        p.on("request", lambda req: self.pending.add(req) if "/api/" in req.url else None)
        p.on("requestfinished", lambda req: self.pending.discard(req))
        p.on("requestfailed", lambda req: self.pending.discard(req))
        p.set_default_timeout(10000)
        if self._testMethodName.startswith("test_featured"):
            self.feed_calls = []
            p.route("**/api/featured/**", self.featured_route)
        else:
            p.add_init_script("localStorage.setItem('forge.featured', 'false')")
        p.goto(self.url)
        if self._testMethodName.startswith("test_password_"):
            p.wait_for_selector("#login")
            return
        p.fill("[name=password]", self.env["FORGESLICE_PASSWORD"])
        p.click("#login [type=submit]")
        p.wait_for_selector(".hero")
        if self._testMethodName.startswith("test_featured"):
            p.wait_for_selector('#pick-list[aria-busy="false"]')

    def act(self, action, val=None):
        self.p.locator(
            f'[data-action="{action}"]' + (f'[data-v="{val}"]' if val is not None else "")
        ).first.click()

    def reload_settings(self):
        """Reload between background requests. WebKit reports an interrupted one as a page error."""
        self.act("pick-printer")  # Settings doesn't poll for updates behind an open sheet.
        self.p.wait_for_selector("#sheet[open]")
        for _ in range(200):
            self.p.wait_for_timeout(50)
            if not self.pending:
                break
        else:
            self.fail("Requests did not settle")
        self.p.reload()

    def test_bambu_add_and_control(self):
        p = self.p
        sim = subprocess.Popen(
            [sys.executable, "-m", "tools.bambu_simulator"], cwd=ROOT, stdout=subprocess.PIPE, text=True
        )
        self.addCleanup(sim.stdout.close)
        self.addCleanup(sim.wait, 10)
        self.addCleanup(sim.kill)
        self.assertIn("access code", sim.stdout.readline())
        self.act("pick-printer")
        self.act("bambu-find")
        # Loopback is never scanned, so use the address form.
        p.fill("#bambu-host [name=host]", "127.0.0.1")
        p.click("#bambu-host [type=submit]")
        p.wait_for_selector("#bambu")
        self.assertIn("P1S", p.locator("#sheet h2").inner_text())
        p.fill("#bambu [name=code]", "wrong123")
        p.click("#bambu [type=submit]")
        p.locator("#sheet .problem", has_text="Access code not accepted").wait_for()
        p.fill("#bambu [name=code]", "12345678")
        p.click("#bambu [type=submit]")
        p.wait_for_selector('[data-action="control"][data-v="pause"]')
        self.assertIn("Bambu Lab P1S", p.locator(".annotation").inner_text())
        self.assertEqual(p.locator("#console-inline").count(), 0)
        self.assertEqual(p.locator('[data-v="emergency_stop"]').count(), 0)
        camera = p.locator("#camera")
        camera.wait_for()
        for _ in range(50):
            if camera.evaluate("el => el.naturalWidth"):
                break
            p.wait_for_timeout(100)
        else:
            self.fail("No camera picture")
        self.act("control", "pause")
        p.wait_for_selector('[data-action="control"][data-v="resume"]')
        self.act("speed")
        self.act("bambu-speed", 3)
        p.locator("#sensors", has_text="124%").wait_for()
        # Slicing stays on SimpleAF machines.
        p.goto(self.url + "/#prepare")
        self.assertEqual(p.locator("#machine option", has_text="P1S").count(), 0)
        self.assertEqual(self.errors, [])

    def test_password_setup_and_new_browser(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 640})
        code = (Path(self.env["FORGESLICE_DATA"]) / "setup-code").read_text().strip()
        phrase = "A test passphrase 123"
        p.fill("[name=setup_code]", code)
        p.fill("[name=password]", phrase)
        p.fill("[name=confirm_password]", phrase + "x")
        p.click("#login [type=submit]")
        p.wait_for_selector("#toast.err")
        p.fill("[name=confirm_password]", phrase)
        p.click("#login [type=submit]")
        p.wait_for_selector(".hero")
        self.assertFalse(p.locator(".workshop-password").count())
        # A new browser context shares neither cookies nor local storage.
        other = p.context.browser.new_page(viewport={"width": 320, "height": 640})
        self.addCleanup(other.close)
        other.add_init_script("localStorage.setItem('forge.featured', 'false')")
        other.goto(self.url)
        other.wait_for_selector("#login")
        self.assertNotIn("key", other.locator("#login").inner_text().lower())
        self.assertEqual(other.locator("#login input:visible").count(), 1)
        self.assertEqual(
            other.locator("[name=password]").get_attribute("autocomplete"), "current-password"
        )
        self.assertLessEqual(other.evaluate("document.documentElement.scrollWidth"), 320)
        other.fill("[name=password]", phrase)
        other.click("[data-action=reveal-password]")
        self.assertEqual(other.locator("[name=password]").get_attribute("type"), "text")
        other.click("[data-action=reveal-password]")
        other.click("#login [type=submit]")
        other.wait_for_selector(".hero")
        self.act("settings")
        self.act("password")
        p.fill("[name=current_password]", phrase)
        p.fill("[name=new_password]", phrase + "!")
        p.fill("[name=confirm_password]", phrase + "!")
        p.click("#password-form [type=submit]")
        p.wait_for_selector("#password-form", state="detached")
        self.reload_settings()
        p.wait_for_selector(".workshop-password")
        other.reload()
        other.wait_for_selector("#login")
        other.fill("[name=password]", phrase + "!")
        other.click("#login [type=submit]")
        other.wait_for_selector(".hero")
        self.assertNotIn(phrase, p.evaluate("JSON.stringify(localStorage)"))
        self.assertFalse(self.errors)

    def test_password_upgrade(self):
        p = self.p
        p.fill("[name=password]", "previous-installation-key")
        p.click("#login [type=submit]")
        p.wait_for_selector("#password-form")
        self.act("close")
        p.reload()
        p.wait_for_selector(".hero")
        self.act("settings")
        self.act("password")
        self.assertFalse(p.locator("[name=current_password]").count())
        for name in ("new_password", "confirm_password"):
            p.fill(f"[name={name}]", "a brand new phrase")
        p.click("#password-form [type=submit]")
        p.wait_for_selector("#password-form", state="detached")
        self.act("logout")
        p.wait_for_selector("#login")
        self.assertNotIn("key", p.locator("#login").inner_text().lower())
        p.fill("[name=password]", "a brand new phrase")
        p.click("#login [type=submit]")
        p.wait_for_selector(".workshop-password")
        self.assertFalse(self.errors)

    def first_cover_width(self):
        image = self.p.locator(".mf-row").first.locator("img[src]")
        return image.evaluate("async img => { await img.decode(); return img.naturalWidth }")

    def test_manyfold_library_scan(self):
        p = self.p
        calls = []
        covers = []
        fresh = False

        failed = False
        resume = Event()

        class Catalog(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path != "/models":
                    return self.send_error(404)
                page = int(parse_qs(url.query)["page"][0])
                calls.append(page)
                if failed or (page == 2 and calls.count(2) == 1):
                    return self.send_error(503)
                if page == 5:
                    resume.wait(10)
                # Adjacent pages overlap by one entry.
                start = (page - 1) * 3
                keys = [100] if fresh else range(max(1, start), start + 4)
                data = {
                    "member": [
                        {"@id": f"/models/{j}", "name": "A unique spool" if j == 42 else f"Clip {j}"}
                        for j in keys
                    ],
                    "totalItems": 1 if fresh else 42,
                    "view": {"next": not fresh and page < 14},
                }
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.manyfold.v0+json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except BrokenPipeError:
                    pass  # Pausing can cancel the request.

        catalog = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Catalog))
        thread = Thread(target=catalog.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(catalog.shutdown)
        self.addCleanup(resume.set)
        address = f"http://127.0.0.1:{catalog.server_port}"

        def cover(route):
            covers.append(urlsplit(route.request.url).path.split("/")[-1])
            if covers[-1] == "1":
                return route.fulfill(
                    path=str(ROOT / "static" / "gallery" / "axis.webp"), content_type="image/webp"
                )
            return route.fulfill(status=204)

        p.route("**/api/manyfold/cover/**", cover)
        p.click('nav a[href="#library"]')
        self.act("mf-browse")
        p.wait_for_selector(".empty")
        self.act("connect-catalog", "manyfold")
        p.fill("#catalog-form [name=url]", address)
        p.click("#catalog-form [value=save]")
        p.wait_for_selector('#mf-message:has-text("HTTP 503")')
        self.assertEqual(p.locator(".mf-row").count(), 3)
        self.assertGreater(self.first_cover_width(), 0)
        self.act("mf-scan")
        p.wait_for_selector('.mf-row[data-v="6"]')
        self.act("mf-pause")
        p.wait_for_selector('#mf-status:has-text("Paused")')
        self.assertIn("Resume", p.inner_text("#mf-scan-action"))
        resume.set()
        self.act("mf-scan")
        p.wait_for_selector('#mf-status:has-text("42 models")')
        self.assertEqual(calls.count(1), 1)
        self.assertFalse(p.is_visible("#mf-progress"))
        self.assertEqual(p.locator(".mf-row").count(), 40)
        self.assertNotIn("40", covers)
        self.act("mf-more")
        self.assertEqual(p.locator(".mf-row").count(), 42)
        p.fill("#mf-query", "spool UNIQUE")
        self.assertEqual(p.locator(".mf-row").count(), 1)
        self.assertIn("A unique spool", p.inner_text(".mf-row"))
        p.fill("#mf-query", "no match")
        self.act("mf-clear")
        self.act("mf-sort")
        self.assertEqual(p.locator(".mf-row").first.get_attribute("data-v"), "42")
        for width in (320, 390, 844):
            p.set_viewport_size({"width": width, "height": 720})
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)
        self.assertEqual(covers.count("1"), 1)
        self.act("library")
        p.wait_for_selector("#localQ")
        self.act("mf-browse")
        p.wait_for_selector('#mf-status:has-text("42 models")')
        p.reload()
        p.wait_for_selector('#mf-status:has-text("Updated")')
        self.assertEqual(calls.count(1), 1)
        self.assertIn("Rescan", p.inner_text("#mf-scan-action"))
        failed = True
        self.act("mf-scan")
        p.wait_for_selector('#mf-message:has-text("last saved list")')
        p.fill("#mf-query", "unique")
        self.assertEqual(p.locator(".mf-row").count(), 1)
        self.assertIn("A unique spool", p.inner_text(".mf-row"))
        p.fill("#mf-query", "")
        failed = False
        fresh = True
        self.act("mf-scan")
        p.wait_for_selector('.mf-row[data-v="100"]')
        self.assertEqual(p.locator(".mf-row").count(), 1)
        self.act("library")
        p.wait_for_selector("#localQ")
        self.assertEqual(p.locator('[data-action="local"]').count(), 0)
        self.assertFalse(self.errors)

    def test_manyfold_connect_import_and_slice(self):
        # Exercise the actual HTTP adapter and storage against an isolated catalog.
        class Catalog(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                path = urlsplit(self.path).path
                base = "/models/axis"
                part = base + "/model_files/first"
                raw = base + "/raw/axis.stl"
                cover = base + "/model_files/photo"
                image = base + "/raw/axis.webp"
                model = {
                    "@id": base,
                    "name": "Axis",
                    "hasPart": [
                        {"@id": part, "name": "axis.stl"},
                        {"@id": cover, "name": "axis.webp", "encodingFormat": "image/webp"},
                    ],
                }
                if self.headers.get("Authorization") != "Bearer local-test-only":
                    return self.send_error(401)
                if path == raw:
                    body = (ROOT / "samples" / "axis.stl").read_bytes()
                    content_type = "model/stl"
                elif path == image:
                    body = (ROOT / "static" / "gallery" / "axis.webp").read_bytes()
                    content_type = "image/webp"
                else:
                    data = {
                        "/models": {"member": [{"@id": base, "name": "Axis"}]},
                        base: model,
                        part: {"contentUrl": raw},
                        cover: {"contentUrl": image},
                    }
                    if (
                        path not in data
                        or self.headers.get("Accept") != "application/vnd.manyfold.v0+json"
                    ):
                        return self.send_error(404)
                    body = json.dumps(data[path]).encode()
                    content_type = "application/vnd.manyfold.v0+json"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        catalog = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Catalog))
        thread = Thread(target=catalog.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(catalog.shutdown)
        address = f"http://127.0.0.1:{catalog.server_port}"
        p = self.p
        p.set_viewport_size({"width": 320, "height": 720})
        self.act("source", "manyfold")
        p.wait_for_selector("#catalog-form")
        self.act("close")
        self.act("settings")
        self.act("connect-catalog", "manyfold")
        p.fill("#catalog-form [name=url]", address + "/api/")
        p.click("#catalog-form [value=test]")
        p.wait_for_selector("#sheet .problem:not(:empty)")
        p.select_option("#catalog-form [name=auth]", "token")
        p.fill("#catalog-form [name=token]", "local-test-only")
        p.click("#catalog-form [value=test]")
        p.wait_for_selector('#catalog-result:has-text("Connection successful")')
        self.assertTrue(
            p.evaluate(
                "document.querySelector('#sheet').scrollWidth <= document.querySelector('#sheet').clientWidth"
            )
        )
        p.click("#catalog-form [value=save]")
        p.wait_for_selector('[data-action=connect-catalog]:has-text("Edit Manyfold")')
        self.reload_settings()
        self.act("connect-catalog", "manyfold")
        self.assertEqual(p.locator("#catalog-form [name=url]").input_value(), address)
        self.assertEqual(p.locator("#catalog-form [name=auth]").input_value(), "keep")
        self.assertNotIn("local-test-only", p.content() + p.evaluate("JSON.stringify(localStorage)"))
        self.act("close")
        p.click('nav a[href="#discover"]')
        p.fill("#search input", "Axis")
        self.act("source", "manyfold")
        p.wait_for_selector('#hit-grid [data-action=remote]:has-text("Axis")')
        self.act("clear")
        self.act("source", "manyfold")
        p.wait_for_selector("[data-action=mf-open][data-v=axis]")
        self.assertEqual(self.first_cover_width(), 384)
        p.fill("#mf-query", "Axis")
        self.act("mf-open", "axis")
        self.act("take-file", "0")
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertEqual(p.locator("#slider").get_attribute("max"), "100")
        p.click('nav a[href="#library"]')
        self.act("mf-browse")
        p.wait_for_selector('.mf-saved:has-text("Saved here")')
        self.act("mf-open", "axis")
        self.act("take-file", "0")
        p.wait_for_selector("#fitmsg.good")
        p.click('nav a[href="#library"]')
        p.wait_for_selector('#localResults [data-action="local"]')
        self.assertEqual(p.locator('#localResults [data-action="local"]').count(), 1)
        self.act("settings")
        self.act("connect-catalog", "manyfold")
        self.act("reset-catalog", "manyfold")
        self.act("confirm")
        p.wait_for_selector('[data-action=connect-catalog]:has-text("Connect Manyfold")')
        self.assertFalse(self.errors)

    def test_featured_gallery(self):
        p = self.p
        self.assertEqual(p.locator(".feature-card").count(), 2)
        self.assertIn("saved", p.locator(".feature-status").inner_text())
        for width in (320, 390, 844, 1420):
            p.set_viewport_size({"width": width, "height": 740})
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)
        p.set_viewport_size({"width": 320, "height": 720})
        self.act("feature-all")
        p.wait_for_selector(".feature-top")
        p.wait_for_selector('#pick-list[aria-busy="false"]')
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("feature-source", "github")
        p.wait_for_selector(".feature-card")
        self.assertEqual(p.locator(".feature-card").count(), 1)
        self.assertIn("ForgeSlice pick", p.locator(".feature-origin").inner_text())
        self.act("feature-refresh")
        p.wait_for_selector('#pick-list[aria-busy="false"]')
        self.assertTrue(any("github?refresh=true" in u for u in self.feed_calls))
        self.act("feature-source", "printables")
        p.wait_for_selector(".feature-card")
        self.assertIn("<tray>", p.locator(".feature-title").inner_text())
        p.route(
            "**/api/detail?**",
            lambda r: r.fulfill(
                json={
                    **self.feature_fixture("printables"),
                    "files": [{"name": "tray.stl", "id": "44", "size": 210}],
                }
            ),
        )
        self.act("feature-open")
        p.wait_for_selector('[data-action="take-file"]')
        self.assertIn("tray.stl", p.locator("dialog").inner_text())
        self.assertIn("CC0", p.locator("dialog").inner_text())
        self.act("close")
        p.route(
            "https://www.nexprint.com/**", lambda r: r.fulfill(content_type="text/html", body="Catalog")
        )
        self.act("feature-nex")
        p.wait_for_selector("#nex-frame")
        self.assertEqual(
            p.locator("#nex-out").get_attribute("href"), "https://www.nexprint.com/en/models"
        )
        self.act("discover")
        p.wait_for_selector(".hero")
        self.act("settings")
        self.act("feature-toggle")
        p.wait_for_selector("[data-action=feature-toggle][aria-pressed=false]")
        visited = len(self.feed_calls)
        p.click('nav a[href="#discover"]')
        p.wait_for_selector(".hero")
        self.assertFalse(p.locator("#featured").count())
        self.assertEqual(len(self.feed_calls), visited)
        self.assertFalse(self.errors)

    def test_featured_outage(self):
        p = self.p
        self.act("source", "github")
        p.wait_for_selector('[data-action="feature-retry"]')
        self.assertTrue(p.locator(".hero").is_visible())
        self.act("feature-retry")
        p.wait_for_selector('[data-action="feature-retry"]')
        self.assertTrue(any("github?refresh=true" in u for u in self.feed_calls))
        self.act("source", "all")
        p.wait_for_selector(".feature-card")
        self.assertIn("GitHub unavailable", p.locator(".feature-status").inner_text())
        self.assertIn("Printables", p.locator(".feature-origin").inner_text())
        self.assertFalse(self.errors)

    @staticmethod
    def feature_fixture(provider):
        return dict(
            id="88",
            provider=provider,
            creator="Designer",
            license="CC0",
            image="/static/gallery/helix.webp",
            url="https://example.test/detail",
            title="Small <tray> and holder",
        )

    def featured_route(self, r):
        self.feed_calls.append(r.request.url)
        provider = urlsplit(r.request.url).path.split("/")[-1]
        if self._testMethodName == "test_featured_outage" and provider == "github":
            return r.fulfill(status=503, json={"detail": "Try later"})
        r.fulfill(
            json=dict(
                items=[self.feature_fixture(provider)], fetched=1711020645, stale=provider == "github"
            )
        )

    def test_phone_project_handoff(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 700})
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        p.fill('[data-option="infill"]', "35")
        p.locator('[data-option="infill"]').blur()
        self.act("export-project")
        self.act("create-project")
        p.wait_for_selector(".project-review", timeout=45000)
        self.assertEqual(p.locator('[data-action="transfer"]').count(), 0)
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        path = p.locator(".project-review a[download]").get_attribute("href")
        f = p.request.get(self.url + path)
        self.assertEqual(f.status, 200)
        p.click('nav a[href="#jobs"]')
        self.act("job-filter", "project")
        p.fill("#job-search", "no match")
        p.wait_for_selector('[data-action="clear-jobs"]')
        self.act("clear-jobs")
        p.wait_for_selector(".job")
        p.set_input_files(
            "#upload", {"name": "Phone plate.3mf", "mimeType": "model/3mf", "buffer": f.body()}
        )
        p.wait_for_selector("#fitmsg.good")
        self.act("review-controls")
        p.wait_for_selector('[data-change="infill"]')
        self.act("use-controls")
        self.assertEqual(p.locator('[data-option="infill"]').input_value(), "35")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertEqual(p.locator("#slider").get_attribute("max"), "100")
        p.click('nav a[href="#discover"]')
        p.wait_for_selector(".continue")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.assertFalse(self.errors)

    def test_phone_diagnostics_and_cost(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 675})
        self.act("settings")
        self.act("system")
        p.wait_for_selector('[data-action="system-report"]')
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("close")
        p.click('nav a[href="#discover"]')
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.act("estimate")
        self.assertEqual(
            p.locator("#cost-lines").inner_text().split("Estimated profit")[1].strip().split()[0],
            "$0.00",
        )
        p.fill('[name="labor"]', "60")
        p.fill('[name="minutes"]', "15")
        p.fill('[name="extras"]', "5")
        p.fill('[name="margin"]', "50")
        price = float(p.locator("#quote-total").inner_text().lstrip("$"))
        self.assertGreater(price, 40)
        self.assertLess(price, 42)
        p.fill('[name="margin"]', "100")
        self.assertTrue(p.locator('[data-action="save-price"]').is_disabled())
        p.fill('[name="margin"]', "20")
        self.act("save-rates")
        self.act("close")
        self.act("estimate")
        self.assertEqual(p.locator('[name="margin"]').input_value(), "20")
        self.assertEqual(p.locator('[name="minutes"]').input_value(), "0")
        self.assertFalse(self.errors)

    def test_desktop_detects_startup(self):
        p = self.p
        p.evaluate("""() => {
          const original = window.fetch.bind(window)
          window.fetch = (...args) => args[0] === '/api/updates'
            ? Promise.resolve(Response.json({studio_state:'external',studio:false}))
            : original(...args)
        }""")
        self.act("settings")
        self.act("studio")
        p.wait_for_selector(".desktop-status")
        self.assertNotIn("docker compose", p.locator("#sheet").inner_text())
        p.evaluate("""() => {
          const original = window.fetch.bind(window)
          window.fetch = async (...args) => {
            const response = await original(...args)
            if (args[0] !== '/api/updates') return response
            const state = await response.json()
            return Response.json({...state, studio:true})
          }
        }""")
        p.wait_for_selector('[data-action="connect-studio"]')
        self.assertTrue(p.locator('[data-action="exchange"]').is_visible())
        self.assertFalse(self.errors)

    def test_plugin_shortcuts(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 700})
        p.fill("#search input", "K1 & X1+")
        self.act("plugin-help", "maker")
        p.wait_for_selector(".plug-phone")
        self.assertEqual(
            p.locator(".plug-phone a").get_attribute("href"),
            "https://makerworld.com/en/search/models?keyword=K1%20%26%20X1%2B",
        )
        self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.assertIn("Activate", p.locator(".plug-steps").inner_text())
        self.act("maker-review")
        p.wait_for_selector(".fingerprint")
        self.assertIn("Royrdan", p.locator(".plug-file").inner_text())
        self.assertFalse(p.locator('[data-action="confirm-maker"]').count())
        self.act("close")
        url = "https://makerworld.com/en/models/1512-test#profileId-25"
        p.fill("#search input", url)
        p.click("#search button")
        p.wait_for_selector(".plug-phone")
        self.assertEqual(p.locator(".plug-phone a").get_attribute("href"), url)
        with p.expect_file_chooser() as chooser:
            p.click(".plug-phone [data-action=upload]")
        chooser.value.set_files(ROOT / "samples/axis.stl")
        p.wait_for_selector("#slice-form")
        self.act("pick-printer")
        self.act("bambu-account")
        p.wait_for_selector("#sheet [data-action=bambu-find]")
        self.assertNotIn("docker compose", p.locator("#sheet").inner_text())
        p.locator("#sheet summary").click()
        p.wait_for_selector(".plug-switch")
        self.assertIn("Enable Bambu network plug-in", p.locator(".plug-steps").inner_text())
        self.act("plugin-help", "bamboo")
        p.wait_for_selector("a[href*='shared-plugins/']")
        self.assertIn("Persano", p.locator(".plug-steps").inner_text())
        self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.assertFalse(self.errors)

    def mock_studio(self, info):
        p = self.p
        p.route("**/api/updates", lambda r: r.fulfill(json={"studio": True}))
        p.route("**/api/studio/plugins", lambda r: r.fulfill(json=info))
        p.route(
            "**/static/novnc/core/rfb.js",
            lambda r: r.fulfill(
                content_type="application/javascript",
                body="""
            export default class RFB {
              constructor() {window.connections=(window.connections||0)+1;window.keys=[]}
              addEventListener(name,f){if(name==='connect')f();else window.dropDesktop=f}
              sendKey(...args){window.keys.push(args)}
              disconnect(){}
            }
        """,
            ),
        )

    def test_plugin_bambu_relay_reconnect(self):
        p = self.p
        p.route("**/api/updates", lambda r: r.fulfill(json={"studio": True}))
        info = {"available": True, "network_library": True, "bambu_hint": "home"}
        p.route("**/api/studio/plugins", lambda r: r.fulfill(json=info))
        # noVNC reuses one send buffer, including for pasted text. Simulate a
        # rejected WebSocket, then lose one write response after connecting.
        p.route("**/static/novnc/core/rfb.js", lambda r: r.fulfill(
            content_type="application/javascript",
            body="""
              export default class RFB extends EventTarget {
                constructor(target, transport) {
                  super()
                  if (typeof transport === 'string') {
                    queueMicrotask(() => this.dispatchEvent(new Event('disconnect')))
                    return
                  }
                  this.channel = transport
                  transport.onopen = () => {}
                  transport.onmessage = () => this.dispatchEvent(new Event('connect'))
                  transport.onclose = () => this.dispatchEvent(new Event('disconnect'))
                  this.bytes = new Uint8Array(1)
                }
                sendKey(code) {
                  this.bytes[0] = code
                  this.channel.send(this.bytes)
                  this.bytes[0] = 0
                }
                disconnect() { this.channel?.close() }
              }
            """,
        ))
        p.evaluate("""() => {
            const original = window.fetch, seen = new Set()
            window.relayEvents = []
            window.fetch = async (url, options) => {
                if (!url.startsWith('/api/studio/relay/')) return original(url, options)
                const action = url.split('/').pop()
                const token = options.headers['X-ForgeSlice-Desktop']
                if (action === 'open') {
                    relayEvents.push('open')
                    return Response.json({token: 'screen-' + seen.size})
                }
                if (action === 'read') {
                    if (seen.has(token)) return new Promise((_, reject) =>
                        options.signal.addEventListener('abort', () => reject(Error('closed'))))
                    seen.add(token)
                    return new Response('screen')
                }
                if (action === 'write') {
                    relayEvents.push('write ' + token + ' ' + String.fromCharCode(...options.body))
                    return new Response(null, {status: 410})
                }
                relayEvents.push(action + ' ' + token)
                return new Response(null, {status: 204})
            }
        }""")
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector('#desk-coach:has-text("Bambu Cloud → Login")')
        p.fill("#desk-type", "S7!")
        p.wait_for_selector(".desk-error:has-text('Lost the connection')")
        self.assertEqual(p.input_value("#desk-type"), "")
        self.assertTrue(p.is_disabled("#desk-type"))
        first = ["open", "write screen-0 S7!", "close screen-0"]
        self.assertEqual(p.evaluate("relayEvents"), first)
        self.act("connect-studio")
        p.wait_for_selector('#desk-status:text-is("Orca desktop")')
        p.wait_for_selector('#desk-coach:has-text("Bambu Cloud → Login")')
        self.act("leave-studio")
        p.wait_for_selector("#systems")
        self.assertEqual(p.evaluate("relayEvents"), first + ["open", "close screen-1"])
        self.assertFalse(self.errors)

    def test_plugin_bambu_starts_orca(self):
        p = self.p
        self.mock_studio({"available": True, "bambu_hint": "wizard"})
        state = {"studio": False, "studio_state": "builtin"}
        starts = []

        def launch(route):
            starts.append((route.request.method, urlsplit(route.request.url).query))
            state.update(studio_state="starting")
            route.fulfill(json=state)

        p.route("**/api/updates", lambda r: r.fulfill(json=state))
        p.route("**/api/studio/start*", launch)
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector(".desktop-status:has-text('Starting Orca')")
        self.assertNotIn("docker compose", p.locator("#sheet").inner_text())
        self.assertFalse(p.locator("#desk-surface").count())
        state.update(studio=True, studio_state="ready")
        p.wait_for_selector("#desk-coach:has-text('setup wizard')")
        self.assertEqual(starts, [("POST", "")])
        self.assertEqual(p.evaluate("connections"), 1)
        self.assertFalse(self.errors)

    def test_plugin_bambu_shared_consent_and_dismissal(self):
        p = self.p
        self.mock_studio({"available": True})
        state = {"studio": False, "studio_state": "shared"}
        starts = []

        def launch(route):
            starts.append(urlsplit(route.request.url).query)
            state.update(studio_state="shared_failed" if len(starts) == 1 else "starting")
            route.fulfill(json=state)

        p.route("**/api/updates", lambda r: r.fulfill(json=state))
        p.route("**/api/studio/start*", launch)
        p.route("**/api/printers/bambu/find", lambda r: r.fulfill(json={"printers": [], "networks": []}))
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector(".desktop-status:has-text('workshop files')")
        self.assertEqual(starts, [])
        self.act("start-shared")
        p.wait_for_selector(".desktop-status:has-text('couldn’t start')")
        self.act("start-shared")
        p.wait_for_selector(".desktop-status:has-text('Starting Orca')")
        p.click("#sheet [data-action=bambu-find]")
        p.wait_for_selector("#bambu-host")
        state.update(studio=True, studio_state="ready")
        p.wait_for_timeout(2000)
        self.assertTrue(p.locator("#bambu-host").is_visible())
        self.assertFalse(p.locator("#desk-surface").count())
        self.assertEqual(starts, ["allow_shared=true"] * 2)
        self.assertFalse(self.errors)

    def test_plugin_bambu_timeout_and_busy(self):
        p = self.p
        state = {"studio": False, "studio_state": "starting"}
        p.route("**/api/updates", lambda r: r.fulfill(json=state))
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector(".desktop-status:has-text('Starting Orca')")
        p.evaluate("() => { const now = Date.now(); Date.now = () => now + 160000 }")
        p.wait_for_selector(".desktop-status:has-text('hasn’t connected')")
        state.update(studio=True, studio_state="busy")
        self.act("retry-studio")
        p.wait_for_selector(".desktop-status:has-text('another screen')")
        self.assertFalse(p.locator("#desk-surface").count())
        self.assertFalse(self.errors)

    def test_plugin_bambu_browser_login(self):
        p = self.p
        info = {"available": True, "dialog": "login", "network_library": True, "bounds": [696, 0, 658, 864]}
        self.mock_studio(info)
        calls = []
        target = "https://bambulab.com/sign-in?source=portal&to=%2Fsign-in%2Fcallback"

        def handle(route):
            body = route.request.post_data_json
            calls.append(body)
            if body["action"] == "open":
                route.fulfill(json={"url": target, "port": 40111, "attempt": "a" * 32})
            else:
                info.pop("browser_login", None)
                route.fulfill(json={"accepted": True})

        p.route("**/api/studio/bambu-login", handle)
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector('#desk-surface[data-focus="login"]')
        p.evaluate("""() => {
            const canvas = document.createElement("canvas")
            canvas.style.cssText = "width:100%;height:100%"
            document.querySelector("#desk-surface").append(canvas)
        }""")
        p.touchscreen.tap(200, 245)
        self.assertTrue(p.evaluate("document.activeElement.id === 'desk-type'"))
        p.keyboard.type("Hi!")
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("keys.map(k => k[0])"), [72, 105, 33, 65289])
        self.assertFalse(calls)
        info["browser_login"] = True
        p.wait_for_selector("#bambu-open")
        link = p.locator("#bambu-open")
        self.assertEqual(link.get_attribute("href"), target)
        self.assertEqual(link.get_attribute("target"), "_blank")
        self.assertIn("noreferrer", link.get_attribute("rel"))
        self.assertEqual(calls, [{"action": "open"}])
        for width in (320, 390):
            p.set_viewport_size({"width": width, "height": 700})
            self.assertTrue(p.locator("#sheet").evaluate("el => el.scrollWidth <= el.clientWidth"))
        field = p.locator("#bambu-return")
        local = "http://localhost:40111/?ticket=disposable.sample"
        for wrong in (
            "password", local.replace("40111", "40333"), local.replace("localhost", "example.org"),
            local + "&access_token=never", local + "&ticket=another", local + "#refresh_token=never",
        ):
            field.fill(wrong)
            self.act("bambu-finish")
            p.wait_for_selector("#sheet .problem .note")
            self.assertEqual(field.input_value(), "")
            self.assertEqual(len(calls), 1)
        field.fill(local + "&redirect_url=https://bambulab.com")
        self.act("bambu-finish")
        p.wait_for_selector("#bambu-return", state="detached")
        self.assertEqual(calls[1:], [{"action": "finish", "attempt": "a" * 32, "ticket": "disposable.sample"}])
        self.assertNotIn("disposable.sample", p.evaluate("JSON.stringify([localStorage,sessionStorage,location.href])"))
        self.assertEqual(p.evaluate("keys.length"), 4)
        self.assertFalse(self.errors)

    def test_plugin_bambu_account(self):
        p = self.p
        info = {"available": True, "network_library": True, "plugins": [], "bambu_hint": "home"}
        self.mock_studio(info)
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector('#desk-surface[data-focus="account"]')
        self.assertIn("Bambu Cloud → Login", p.locator("#desk-coach").inner_text())
        self.assertFalse(p.locator("#sheet[open],#printer").count())
        self.assertEqual(p.evaluate("keys"), [])
        self.act("zoom")
        self.assertEqual(p.locator("#desk-surface").get_attribute("data-focus"), "")
        info["dialog"] = "login"
        p.wait_for_selector('#desk-surface[data-focus="login"]')
        for w, h in ((320, 640), (390, 844), (568, 320), (844, 390)):
            p.set_viewport_size({"width": w, "height": h})
            p.wait_for_function("""() => {
              const box=document.querySelector('#desk-surface').getBoundingClientRect()
              const view=document.querySelector('#desktop-view').getBoundingClientRect()
              return view.height >= 120 && Math.abs(box.left + box.width / 2 - (view.left+view.width/2)) < 2
                && [...document.querySelectorAll('.studio-bar,#desk-coach,.studio-screen')].every(
                  bar => bar.scrollWidth <= bar.clientWidth && bar.getBoundingClientRect().right <= innerWidth)
            }""")
        p.set_viewport_size({"width": 390, "height": 844})
        p.focus("#desk-type")
        p.evaluate("""() => {
            Object.defineProperty(visualViewport, 'height', {value: 450, configurable: true})
            visualViewport.dispatchEvent(new Event('resize'))
        }""")
        self.assertLessEqual(p.locator('#desk-type').evaluate("el => el.getBoundingClientRect().bottom"), 450)
        self.assertFalse(p.is_visible("#desk-coach"))
        p.fill("#desk-type", "Test+7!\u00e9")
        self.assertEqual(p.input_value("#desk-type"), "")
        self.assertEqual(p.evaluate("String.fromCodePoint(...keys.map(k=>k[0]))"), "Test+7!\u00e9")
        self.assertNotIn("Test+7!", p.evaluate("JSON.stringify([localStorage,sessionStorage])"))
        p.evaluate("""() => {
            delete visualViewport.height
            visualViewport.dispatchEvent(new Event('resize'))
        }""")
        del info["dialog"]
        p.wait_for_selector('#desk-surface[data-focus="account"]')
        self.act("bambu-step", "device")
        self.assertIn("Device", p.locator("#desk-coach").inner_text())
        self.assertEqual(p.locator("#desk-surface").get_attribute("data-focus"), "")
        self.act("guide-end")
        self.assertEqual(p.locator("#desk-coach").inner_text(), "")
        self.assertFalse(self.errors)

    def test_plugin_bambu_off_center_windows(self):
        p = self.p
        info = {"available": True, "dialog": "wizard", "bounds": [0, 0, 822, 660]}
        self.mock_studio(info)
        self.act("settings")
        self.act("bambu-account")

        def framed(area, x, y, w, h):
            p.wait_for_selector(f'#desk-surface[data-focus="{area}"]')
            p.wait_for_function("""([x, y, w, h]) => {
                const box = document.querySelector('#desk-surface').getBoundingClientRect()
                const view = document.querySelector('#desktop-view').getBoundingClientRect()
                return box.left + box.width * x / 1360 >= view.left - 1 &&
                    box.top + box.height * y / 864 >= view.top - 1 &&
                    box.left + box.width * (x+w) / 1360 <= view.right + 1 &&
                    box.top + box.height * (y+h) / 864 <= view.bottom + 1
            }""", arg=[x, y, w, h])

        framed("wizard", *info["bounds"])
        self.assertFalse(p.locator('[data-action="guide-key"]').count())
        self.act("bambu-step", "next")
        framed("next", 703, 612, 102, 33)
        del info["dialog"]
        # Openbox can put the whole window outside the previous top-left crop.
        info.update(bounds=[524, 325, 836, 539], bambu_hint="network")
        framed("account", 524, 325, 220, 270)
        self.assertIn("network plug-in", p.locator("#desk-coach").inner_text())
        info.update(dialog="preferences", bounds=[620, 216, 644, 648])
        framed("preferences", *info["bounds"])
        self.act("bambu-step", "online")
        framed("online", 902, 250, 60, 260)
        self.act("bambu-step", "plugin")
        framed("plugin", 925, 764, 25, 25)
        info.update(dialog="prompt", bounds=[749, 535, 385, 133])
        framed("prompt", *info["bounds"])
        info.update(dialog="login", bounds=[696, 0, 658, 864])
        framed("login", *info["bounds"])
        self.act("bambu-step", "fields")
        framed("fields", 870, 280, 300, 300)
        self.assertEqual(p.evaluate("keys"), [])
        self.assertFalse(self.errors)

    def test_plugin_bambu_tap_pan_and_pinch(self):
        p = self.p
        self.mock_studio({"available": True, "network_library": True,
                          "bambu_hint": "home", "bounds": [524, 325, 836, 539]})
        self.act("settings")
        self.act("bambu-account")
        p.wait_for_selector('#desk-surface[data-focus="account"]')
        p.evaluate("""() => {
            const canvas = document.createElement('canvas')
            canvas.style.cssText = 'width:100%;height:100%'
            document.querySelector('#desk-surface').append(canvas)
            window.clicks = []
            // Simulate the capture installed by noVNC on mousedown.
            canvas.onmousedown = e => {
                const box = canvas.getBoundingClientRect()
                clicks.push([Math.round((e.clientX-box.x)*1360/box.width),
                             Math.round((e.clientY-box.y)*864/box.height)])
                document.captureElement = canvas
                window.addEventListener('mouseup', () => {
                    document.captureElement = null
                }, {once: true})
            }
            canvas.onmouseup = e => e.stopPropagation()
        }""")
        canvas = p.locator("#desk-surface canvas")
        box = canvas.bounding_box()
        for x, y in [(610, 488), (710, 521)]:
            p.touchscreen.tap(box["x"] + x * box["width"]/1360, box["y"] + y * box["height"]/864)
            self.assertTrue(p.evaluate("document.captureElement === null"))
        for actual, expected in zip(p.evaluate("clicks"), [[610, 488], [710, 521]], strict=True):
            for a, b in zip(actual, expected):
                self.assertAlmostEqual(a, b, delta=1)
        p.mouse.move(260, 300)
        p.mouse.down()
        p.mouse.move(165, 250, steps=4)
        p.mouse.up()
        moved = canvas.bounding_box()
        self.assertAlmostEqual(moved["x"], box["x"] - 95, delta=1)
        self.assertAlmostEqual(moved["y"], box["y"] - 50, delta=1)
        # Untrusted pointer IDs cannot request native capture in a simulated pinch.
        p.evaluate("""() => {
            const pad = document.querySelector('#desk-pan')
            pad.setPointerCapture = () => {}
            function pointer(type, id, x) {
                pad.dispatchEvent(new PointerEvent('pointer' + type, {
                    pointerId:id, clientX:x, clientY:280, pointerType:'touch'
                }))
            }
            pointer('down', 1, 100)
            pointer('down', 2, 200)
            pointer('move', 2, 250)
            pointer('up', 2, 250)
            pointer('up', 1, 100)
            pointer('down', 3, 150)
            pointer('cancel', 3, 150)
            pointer('up', 3, 150)
        }""")
        p.wait_for_timeout(1200)  # The next guide poll must preserve the user's view.
        self.assertAlmostEqual(canvas.bounding_box()["width"], moved["width"] * 1.5, delta=1)
        self.assertEqual(p.evaluate("clicks.length"), 2)
        self.act("zoom")
        self.assertAlmostEqual(canvas.bounding_box()["width"], 390, delta=1)
        self.act("desk-scale", "in")
        self.assertAlmostEqual(canvas.bounding_box()["width"], 585, delta=1)
        self.act("desk-mode")
        self.assertFalse(p.is_visible("#desk-pan"))
        self.assertEqual(p.evaluate("keys"), [])
        self.assertFalse(self.errors)

    def test_plugin_bambu_first_setup_and_reconnect(self):
        p = self.p
        info = {"available": True, "plugins": [], "bambu_hint": "stealth"}
        self.mock_studio(info)
        self.act("pick-printer")
        self.act("bambu-account")
        p.wait_for_selector('#desk-coach:has-text("Stealth mode")')
        self.act("guide-key", "prefs")
        self.assertEqual(
            p.evaluate("keys"),
            [[65507, "ControlLeft", True], [112, "KeyP"], [65507, "ControlLeft", False]],
        )
        info.update(bambu_hint="panel", dialog="preferences")
        p.wait_for_selector('#desk-coach:has-text("Hide login side panel")')
        self.assertEqual(p.locator("#desk-surface").get_attribute("data-focus"), "preferences")
        info.update(bambu_hint="network", network_library=True)
        del info["dialog"]
        p.wait_for_selector('#desk-coach:has-text("install link")')
        p.evaluate("window.dropDesktop()")
        self.assertTrue(p.is_disabled("#desk-type"))
        info.update(bambu_hint="home")
        self.act("connect-studio")
        p.wait_for_selector('#desk-coach:has-text("Bambu Cloud → Login")')
        self.assertEqual(p.evaluate("connections"), 2)
        self.assertEqual(p.evaluate("keys"), [])
        self.act("plugin-help", "bambu")
        self.act("connect-studio", "bambu")
        p.wait_for_selector('#desk-surface[data-focus="account"]')
        self.assertEqual(p.evaluate("connections"), 2)
        self.assertFalse(self.errors)

    def test_plugin_connected_guide(self):
        p = self.p
        self.mock_studio({
            "available": True,
            "network_library": True,
            "plugins": [{
                "plugin_name": "<b>Tab</b>",
                "installed_from": "cloud",
                "installed_version": "1.2",
                "enabled": True,
            }],
        })
        p.fill("#search input", "https://makerworld.com/en/models/234567-sample?ref=private")
        p.click("#search button")
        self.act("connect-studio", "browse")
        p.wait_for_selector("#desk-status:text-is('Orca desktop')")
        self.assertEqual(p.evaluate("keys"), [])
        self.act("guide-key", "search")
        self.assertEqual(p.evaluate("String.fromCodePoint(...keys.map(k=>k[0]))"), "234567")
        p.evaluate("window.keys=[]")
        self.act("studio")
        p.wait_for_selector(".plug-record")
        self.assertIn("<b>Tab</b>", p.locator("#plugin-list").inner_text())
        self.assertFalse(p.locator("#plugin-list b").count())
        self.assertIn("Auto-load on", p.locator("#plugin-list").inner_text())
        self.act("plugin-help", "cloud")
        self.act("connect-studio", "cloud")
        p.wait_for_selector("#desk-status:text-is('Orca desktop')")
        self.act("guide-step", "1")
        self.assertIn("Refresh", p.locator("#desk-coach").inner_text())
        self.act("guide-step", "1")
        self.assertIn("Activate", p.locator("#desk-coach").inner_text())
        self.act("studio")
        self.act("bambu-account")
        self.act("bambu-step", "setup")
        self.act("guide-key", "prefs")
        self.assertEqual(
            p.evaluate("keys"),
            [[65507, "ControlLeft", True], [112, "KeyP"], [65507, "ControlLeft", False]],
        )
        for w, h in ((320, 640), (568, 320), (844, 390)):
            p.set_viewport_size({"width": w, "height": h})
            p.wait_for_function("""() => [...document.querySelectorAll('.studio-bar,#desk-coach,.studio-screen')].every(
              bar => bar.scrollWidth <= bar.clientWidth && bar.getBoundingClientRect().right <= window.innerWidth)
              && document.querySelector('#desktop-view').clientHeight >= 120""")
        self.act("guide-end")
        self.assertEqual(p.locator("#desk-coach").inner_text(), "")
        self.act("studio")
        self.act("plugin-help", "maker")
        self.act("maker-review")
        p.route("**/api/studio/makerworld", lambda r: r.fulfill(json={"name": "makerworld_tab.py"}))
        self.act("confirm-maker")
        self.act("connect-studio", "local")
        self.act("guide-step", "1")
        self.act("guide-key", "path")
        p.wait_for_function("() => keys.length > 12")
        self.assertEqual(
            p.evaluate("String.fromCodePoint(...keys.slice(6).map(k=>k[0]))"),
            "/exchange/makerworld_tab.py",
        )
        self.assertEqual(p.evaluate("connections"), 1)
        self.assertFalse(self.errors)

    def test_phone_plugin_review(self):
        p = self.p
        self.act("settings")
        self.act("studio")
        p.wait_for_selector(".desktop-status")
        self.assertTrue(
            p.locator('a[href="https://cloud.orcaslicer.com/app/plugins/plugin-hub"]').is_visible()
        )
        with p.expect_file_chooser() as chooser:
            self.act("stage-plugin")
        chooser.value.set_files(
            {"name": "demo.py", "mimeType": "text/plain", "buffer": b"# sample only"}
        )
        p.wait_for_selector(".fingerprint")
        self.assertIn("demo.py", p.locator(".plug-file").inner_text())
        self.assertEqual(p.locator('[data-action="confirm-plugin"]').count(), 0)
        self.assertFalse(self.errors)

    def test_settings_extensions_and_version(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 700})
        self.act("settings")
        about = p.locator("details").filter(has=p.locator('summary:has-text("About ForgeSlice")')).last
        about.locator("summary").first.click()
        self.assertIn(f"ForgeSlice {__version__}", about.inner_text())
        self.assertTrue(
            about.locator('a:has-text("Release notes")')
            .get_attribute("href")
            .endswith("/v" + __version__)
        )
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("updates")
        p.wait_for_selector(".version-card")
        self.assertIn(orca_version(), p.locator(".version-card").inner_text())
        self.act("update-setting", "daily")
        p.wait_for_selector('[data-v="daily"][aria-pressed=true]')
        self.assertTrue(p.locator('[data-v="auto"]').is_disabled())
        # Delay the real save response until after the user has switched panels.
        p.evaluate("""() => {
          const original = window.fetch.bind(window)
          window.fetch = async (...args) => {
            const response = await original(...args)
            if (args[0] === '/api/updates/off')
              await new Promise(resolve => {
                window.releasePolicy = resolve
                document.documentElement.dataset.policy = 'pending'
              })
            return response
          }
        }""")
        self.act("update-setting", "off")
        p.wait_for_selector("html[data-policy=pending]", state="attached")
        self.act("close")
        self.act("studio")
        p.wait_for_selector(".desktop-status")
        p.evaluate("() => window.releasePolicy()")
        p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        self.assertTrue(p.locator(".desktop-status").is_visible())
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("close")
        self.act("addons")
        self.act("review-addon", "0")
        self.act("install-addon")
        p.wait_for_selector('[data-action="remove-addon"]')
        self.act("close")
        p.click('nav a[href="#discover"]')
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        p.locator("summary").filter(has_text="Mobile add-ons").click()
        self.act("apply-addon")
        self.act("confirm")
        self.assertEqual(p.locator('[data-option="infill"]').input_value(), "25")
        self.assertEqual(p.locator('[data-option="walls"]').input_value(), "5")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertFalse(self.errors)

    def test_monitor_phone(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Shop K1")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        self.act("settings")
        self.act("ai-monitor")
        p.wait_for_selector("button:has-text('Continue with ChatGPT')")
        # No outbound requests. Intercept a simulated approval and a one-shot prediction.
        p.route(
            "**/api/monitor/chatgpt/start",
            lambda route: route.fulfill(
                json={"url": "https://auth.openai.com/api/accounts/authorize?state=mock", "paste": True}
            ),
        )
        p.route(
            "**/api/monitor/chatgpt/finish",
            lambda route: route.fulfill(
                json={
                    "welcome": True,
                    "account": "sample",
                    "accounts": [
                        {"id": "sample", "label": "Test account", "connected": True, "saved": True}
                    ],
                }
            ),
        )
        p.route(
            "**/api/monitor/models",
            lambda route: route.fulfill(json=[{"id": "printer-vl", "label": "Printer vision"}]),
        )
        def test_photo(route):
            builtin = route.request.post_data_json["options"]["source"] == "builtin"
            message = "No spaghetti detected · Spaghetti score 3/100" if builtin else "No visible failure (98%)"
            route.fulfill(json={"result": message})

        p.route("**/api/monitor/printers/*/test", test_photo)
        self.act("ai-connect")
        p.fill("#ai-address", "127.0.0.1:1455/auth/callback?state=mock&code=example")
        self.act("ai-welcome")
        p.wait_for_selector("#ai-form select[name=model]")
        self.assertEqual(p.input_value("#ai-form [name=model]"), "printer-vl")
        p.click("#ai-test")
        p.wait_for_selector('#ai-result:has-text("Test only")')
        p.click('#ai-form [data-source="local"]')
        p.fill("#ai-form [name=url]", sim)
        p.click("#ai-list")
        p.select_option("#ai-pick", "printer-vl")
        self.assertEqual(p.input_value("#ai-form [name=model]"), "printer-vl")
        self.assertEqual(p.input_value("#ai-form [name=mode]"), "warn")
        p.select_option("#ai-form [name=mode]", "pause")
        p.select_option("#ai-form [name=interval]", "120")
        for width in (320, 390):
            p.set_viewport_size({"width": width, "height": 700})
            self.assertLessEqual(p.locator("#sheet").evaluate("e => e.scrollWidth - e.clientWidth"), 1)
        p.click("#ai-form [type=submit]")
        p.wait_for_selector("#sheet", state="hidden")
        p.click('nav a[href="#live"]')
        p.wait_for_selector('.ai-live:has-text("Ollama · Pause & warn")')
        self.act("ai-monitor")
        self.assertEqual(p.input_value("#ai-form [name=interval]"), "120")
        p.click('#ai-form [data-source="builtin"]')
        self.assertEqual(p.locator('#ai-form [data-source]').count(), 3)
        self.assertEqual(p.locator('#ai-form [name=model], #ai-form [name=url]').count(), 0)
        self.assertEqual(p.input_value("#ai-form [name=mode]"), "warn")
        self.assertEqual(p.inner_text("#ai-minimum"), "Min. score")
        for width in (320, 390):
            p.set_viewport_size({"width": width, "height": 700})
            self.assertLessEqual(p.locator("#sheet").evaluate("e => e.scrollWidth - e.clientWidth"), 1)
        with p.expect_request("**/api/monitor/printers/*/test") as request:
            p.click("#ai-test")
        self.assertEqual(request.value.post_data_json["options"]["source"], "builtin")
        p.wait_for_selector('#ai-result:has-text("Spaghetti score 3/100")')
        self.assertIn("Test only", p.inner_text("#ai-result"))
        p.select_option("#ai-form [name=threshold]", "95")
        p.click('#ai-form [type="submit"]')
        p.wait_for_selector("#sheet", state="hidden")
        p.wait_for_selector('.ai-live:has-text("Built-in detector · Warn only")')
        self.act("ai-monitor")
        self.assertEqual(p.get_attribute('[data-source="builtin"]', "aria-pressed"), "true")
        self.assertEqual(p.input_value("#ai-form [name=threshold]"), "95")
        p.click("#ai-off")
        p.wait_for_selector("#sheet", state="hidden")
        p.wait_for_selector('.ai-live:has-text("Off")')
        self.assertFalse(self.errors)

    def test_console_live(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        messages = [dict(time=1710000000 + j, kind="response", message=f"Line {j}") for j in range(18)]
        messages.extend(
            [
                dict(time=1710000021, kind="command", message="M117 Printing"),
                dict(time=1710000022, kind="alert", message="!! Check <img src=x> sensor"),
            ]
        )
        failing = False
        original = []

        def history(route):
            key = urlsplit(route.request.url).path.split("/")[-2]
            if not original:
                original.append(key)
            if key != original[0]:
                return route.fulfill(
                    json={
                        "version": "second",
                        "entries": [dict(time=1710000000, kind="response", message="Second printer")],
                    }
                )
            if failing:
                return route.fulfill(status=502, json={"detail": "down"})
            return route.fulfill(json={"version": str(len(messages)), "entries": messages})

        p.route("**/api/printers/*/console?**", history)
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "First")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        p.wait_for_selector("#console-inline .console-entry.alert")
        self.assertEqual(p.locator("#console-inline img").count(), 0)
        self.assertIn("<img src=x>", p.inner_text(".console-entry.alert"))
        self.assertTrue(
            p.locator(".console-lines").evaluate("(x)=>x.scrollHeight-x.clientHeight-x.scrollTop < 3")
        )
        p.locator(".console-lines").evaluate("(x)=>x.scrollTop=0")
        p.wait_for_selector('.console-state:has-text("Held")')
        messages.append(dict(time=1710000023, kind="response", message="After hold"))
        self.act("console-hold")
        p.wait_for_selector('.console-entry:has-text("After hold")')
        self.act("console-expand")
        p.wait_for_selector("#console-expanded")
        for width in (320, 390, 844):
            p.set_viewport_size({"width": width, "height": 740})
            self.assertTrue(p.locator("#sheet").evaluate("(e) => e.scrollWidth <= e.clientWidth"))
        p.select_option("#console-expanded select", "alert")
        self.assertEqual(p.locator("#console-expanded .console-entry").count(), 1)
        p.fill("#console-expanded input", "nonsense")
        self.assertIn("No matching", p.inner_text("#console-expanded"))
        self.act("close")
        self.act("console-toggle")
        self.assertFalse(p.is_visible("#console-inline .console-lines"))
        failing = True
        self.act("console-toggle")
        p.wait_for_selector("#console-inline .console-error:not(:empty)")
        self.assertTrue(p.is_visible("#camera"))
        self.assertTrue(p.is_visible("#sensors .ready"))
        self.act("pick-printer")
        self.act("add-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Second")
        p.click("#printer [type=submit]")
        p.wait_for_selector('.console-entry:has-text("Second printer")')
        self.assertNotIn("After hold", p.inner_text("#console-inline"))
        p.click('nav a[href="#library"]')
        p.wait_for_selector("#localQ")
        self.assertFalse(p.is_visible(".printer-console"))
        self.assertFalse(self.errors)

    def test_phone_print_code(self):
        p = self.p
        port = local_port()
        sim = self.start(
            port, "/server/webcams/list", "tools.simulator", "--port", str(port), "--duration", "300"
        )
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Workshop")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        self.act("settings")
        self.act("print-code")
        p.wait_for_selector("#print-code")
        for width in (320, 390, 844):
            p.set_viewport_size({"width": width, "height": 740})
            self.assertTrue(p.locator("#sheet").evaluate("(e)=> e.scrollWidth <= e.clientWidth"))
        p.set_viewport_size({"width": 320, "height": 740})
        before = p.input_value("#code-before")
        self.assertIn("START_PRINT", before)
        self.assertEqual(p.input_value("#code-after"), "END_PRINT")
        p.fill("#code-after", "M117 Missing shutdown")
        self.act("editor-console")
        p.wait_for_selector('#editor-console .console-entry:has-text("Simulator ready")')
        self.act("editor-console")
        self.assertEqual(p.input_value("#code-after"), "M117 Missing shutdown")
        p.click("#print-code [type=submit]")
        p.wait_for_selector('#sheet .problem:has-text("END_PRINT")')
        p.fill("#code-before", "M117 Welcome\n" + before)
        p.fill("#code-after", "END_PRINT\nM117 Done")
        p.click("#print-code [type=submit]")
        p.wait_for_selector('.code-button:has-text("Custom")')
        self.reload_settings()
        p.wait_for_selector('.code-button:has-text("Custom")')
        p.click('nav a[href="#discover"]')
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        self.act("print-code")
        self.assertIn("M117 Welcome", p.input_value("#code-before"))
        self.act("reset-code", "before")
        self.assertEqual(p.input_value("#code-before"), before)
        self.assertEqual(p.input_value("#code-after"), "END_PRINT\nM117 Done")
        self.act("close")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        p.locator("summary").filter(has_text="Custom print G-code").click()
        p.wait_for_selector('.code-review:has-text("M117 Done")')
        self.assertIn("EXTRUDER_TEMP=215 BED_TEMP=60", p.inner_text(".code-review"))
        self.assertIn("M117 Welcome", p.inner_text(".code-review"))
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("transfer", "start")
        self.assertTrue(p.locator("#transfer button").is_disabled())
        self.assertIn("custom G-code", p.inner_text("#transfer"))
        self.act("close")
        self.act("reslice")
        self.act("print-code")
        self.act("reset-code", "before")
        self.act("reset-code", "after")
        p.click("#print-code [type=submit]")
        p.wait_for_selector('.code-button:has-text("SimpleAF defaults")')
        p.click('nav a[href="#jobs"]')
        self.act("job")
        p.wait_for_selector('.note:has-text("G-code changed")')
        self.assertEqual(p.locator('[data-action="transfer"]').count(), 0)
        self.act("reslice")
        p.wait_for_selector("#fitmsg.good")
        self.assertFalse(self.errors)

    def test_phone_print(self):
        p = self.p
        port = local_port()
        sim = self.start(
            port, "/server/webcams/list", "tools.simulator", "--port", str(port), "--duration", "300"
        )
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Studio simulator")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        for _ in range(50):
            if p.locator("#camera").evaluate("(img) => img.naturalWidth") > 0:
                break
            p.wait_for_timeout(100)
        else:
            self.fail("Camera did not decode a frame.")
        p.click('nav a[href="#discover"]')
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertEqual(p.locator("#slider").get_attribute("max"), "100")
        self.act("layer-edge", "first")
        self.act("step", "1")
        p.get_by_text("Z 0.4 mm", exact=True).wait_for()
        self.act("transfer", "upload")
        p.click("#transfer button")
        p.wait_for_selector('[data-action="check-file"]')
        self.act("check-file")
        self.assertIn(f"port {port}", p.inner_text("#check-printer"))
        self.act("confirm")
        p.get_by_text("File matches the reviewed slice.", exact=False).wait_for()
        p.locator('#sheet [data-action="bug-logs"]').click()
        p.wait_for_selector('#bug-events li:has-text("File check")')
        self.assertIn("Upload", p.inner_text("#bug-events"))
        self.assertNotIn("Start", p.inner_text("#bug-events"))
        self.assertNotIn("127.0.0.1", p.inner_text("#bug-events"))
        self.act("close")
        self.act("transfer", "start")
        self.assertTrue(p.locator("#transfer button").is_disabled())
        self.assertTrue(p.locator("#transfer").is_visible())
        for box in p.locator("#transfer input").all():
            box.check()
        p.click("#transfer button")
        p.wait_for_selector('#display-message:has-text("Simulated print in progress")')
        p.wait_for_selector('#console-inline .console-entry:has-text("Simulated print started")')
        self.act("control", "pause")
        self.act("control", "resume")
        self.act("confirm")
        self.act("control", "cancel")
        self.act("confirm")
        p.wait_for_selector("[data-v=pause]", state="hidden")
        self.assertFalse(self.errors)

    def test_phone_transfer_progress(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Workshop K1 Max")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        p.set_viewport_size({"width": 320, "height": 700})
        imports = []
        p.route("**/api/upload", lambda r: imports.append(r))
        p.set_input_files("#upload", ROOT / "samples" / "axis.stl")
        p.wait_for_selector(".transfer-panel progress")
        self.assertEqual(len(imports), 1)
        imports[0].continue_()
        # Software WebGL may still be drawing the first frame of the preview.
        p.wait_for_selector("#fitmsg.good", timeout=30000)
        p.click("#slice", timeout=30000)
        p.wait_for_selector("#slider", timeout=45000)
        sends, reads = [], []
        state = dict(active=True, mode="print", stage="Upload", bytes=262144, total=1048576)

        def progress(route):
            reads.append(route.request.method)
            route.fulfill(json={**state, "request_id": sends[0].request.post_data_json["request_id"]})

        p.route("**/api/jobs/*/send", lambda r: sends.append(r))
        p.route("**/api/jobs/*/transfer-progress", progress)
        self.act("transfer", "start")
        for box in p.locator("#transfer input").all():
            box.check()
        p.click("#transfer button")
        panel = p.locator(".transfer-panel")
        panel.get_by_text("25%", exact=True).wait_for()
        self.assertIn("Uploading G-code", panel.inner_text())
        self.assertEqual(panel.locator("progress").evaluate("el => el.position"), 0.25)
        self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.act("close")
        self.assertFalse(p.locator('[data-action="transfer"][data-v="start"]').is_visible())
        self.act("show-transfer")
        state.update(bytes=1048576)
        panel.get_by_text("Confirming upload").wait_for()
        state.update(stage="Verification", bytes=524288, notice="Retry")
        panel.get_by_text("50%", exact=True).wait_for()
        self.assertIn("Retrying", panel.inner_text())
        self.assertIn("Verifying G-code", panel.inner_text())
        state.update(stage="Readiness", bytes=None, total=None, notice="")
        panel.get_by_text("Checking print queue").wait_for()
        state.update(stage="Start")
        panel.get_by_text("Starting print").wait_for()
        self.assertNotIn("100%", panel.inner_text())
        self.assertEqual(panel.locator("li.done").count(), 4)
        self.assertEqual(len(sends), 1)
        self.assertEqual(set(reads), {"GET"})
        # The phone loses the original response. Follow the matching request
        # through confirmation, then read history without resubmitting it.
        self.assertEqual(sends[0].fetch().status, 200)
        sends[0].fulfill(status=504, body="Lost response")
        state.update(notice="Checking")
        panel.get_by_text("Checking print status").wait_for()
        state.update(active=False)
        p.wait_for_selector('#display-message:has-text("Simulated print in progress")')
        self.assertEqual(len(sends), 1)
        self.assertEqual(panel.count(), 0)
        self.assertFalse(self.errors)

    def test_phone_transfer_loss(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Transfer simulator")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        p.set_viewport_size({"width": 320, "height": 700})
        p.set_input_files("#upload", {
            "name": "Downloads – bracket (2).STL", "mimeType": "model/stl",
            "buffer": (ROOT / "samples" / "axis.stl").read_bytes(),
        })
        # Software WebGL may still be drawing the first frame of the preview.
        p.wait_for_selector("#fitmsg.good", timeout=30000)
        p.click("#slice", timeout=30000)
        p.wait_for_selector("#slider", timeout=45000)
        sends = []

        def disconnect(route):
            sends.append(route.request.post_data_json["request_id"])
            if len(sends) == 2:
                # Only the second request reaches ForgeSlice. Its reply never reaches the phone.
                self.assertEqual(route.fetch().status, 200)
            route.fulfill(status=504, body="Gateway timeout")

        p.route("**/api/jobs/*/send", disconnect)

        def confirm():
            self.act("transfer", "start")
            for box in p.locator("#transfer input").all():
                box.check()
            p.click("#transfer button")

        confirm()
        p.get_by_role("button", name="Check Live").wait_for()
        self.assertIn("before sending again", p.inner_text("#sheet"))
        self.assertFalse(p.locator("#transfer").count())
        self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.assertEqual(len(sends), 1)
        self.act("bug-logs")
        p.wait_for_selector('#bug-events li:has-text("Lost transfer reply")')
        self.assertIn("HTTP 504", p.inner_text("#bug-events"))
        self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
        self.act("copy-logs")
        p.locator('#copy-status:not(:empty)').wait_for()
        with p.expect_download() as dl:
            self.act("save-logs")
        text = dl.value.path().read_text()
        self.assertIn("Lost transfer reply", text)
        for private in (sim, sends[0], "Transfer simulator", ".STL"):
            self.assertNotIn(private, text)
        self.act("clear-logs")
        self.act("confirm")
        p.get_by_text("No events yet.", exact=False).wait_for()
        self.act("close")
        confirm()
        p.wait_for_selector('#display-message:has-text("Simulated print in progress")')
        self.assertEqual(len(sends), 2)
        self.assertNotEqual(sends[0], sends[1])
        self.assertFalse(self.errors)

    def test_partial_search_retry_and_library(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 700})
        calls = []

        def search(r):
            provider = parse_qs(urlsplit(r.request.url).query)["provider"][0]
            calls.append(provider)
            if provider == "commons" and calls.count(provider) == 1:
                return r.fulfill(status=503, json={"detail": "Try again"})
            item = dict(id="a", title="Cube " + provider, provider=provider, image="")
            return r.fulfill(json=[item] if provider != "github" else [])

        p.route("**/api/search?**", search)
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        p.click('nav a[href="#discover"]')
        p.fill("#search input", "cube")
        p.click("#search [type=submit]")
        p.wait_for_selector('[data-action="retry-search"]')
        self.assertEqual(p.locator('#results [data-action="local"]').count(), 1)
        self.assertEqual(p.locator('#hit-grid [data-action="remote"]').count(), 1)
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        self.act("retry-search")
        p.wait_for_selector('[data-action="remote"][data-v="1"]')
        self.assertEqual(calls.count("commons"), 2)
        self.assertEqual(calls.count("printables"), 1)
        self.assertEqual(calls.count("github"), 1)
        self.assertEqual(p.locator('[data-action="retry-search"]').count(), 0)
        self.act("library-search")
        p.wait_for_selector('#localResults [data-action="local"]')
        self.assertEqual(p.input_value("#localQ"), "cube")
        self.assertFalse(self.errors)

    def test_nexprint_browser_and_zip_slice(self):
        """Use the actual app around a stand-in for ELEGOO's cross-origin page."""
        p = self.p
        sites = []

        def catalog(r):
            sites.append(r.request.url)
            r.fulfill(content_type="text/html", body="<h1>Model catalog fixture</h1>")

        p.route("https://www.nexprint.com/**", catalog)
        p.route("**/api/search?**", lambda r: r.fulfill(json=[]))
        p.fill("#search input", "K1 Max")
        p.click("#search [type=submit]")
        p.wait_for_selector('[data-action="nex-search"]')
        self.assertFalse(sites)
        self.act("nex-search")
        p.frame_locator("#nex-frame").get_by_text("Model catalog fixture").wait_for()
        self.assertEqual(sites[0], "https://www.nexprint.com/en/search/works?keyword=K1+Max")
        self.assertEqual(p.locator("#nex-out").get_attribute("href"), sites[0])
        self.assertFalse(p.locator('[data-action="nex-inbox"]').count())
        for w, h in ((320, 640), (390, 844), (844, 390), (1024, 768)):
            p.set_viewport_size(dict(width=w, height=h))
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), w)
            bounds = p.locator('[data-action="nex-files"]').bounding_box()
            self.assertLessEqual(bounds["y"] + bounds["height"], h + 1)
        p.set_viewport_size(dict(width=390, height=844))
        p.fill("#nex-term", "https://nexprint.com.evil.test/models/G123")
        p.click("#nex-search button")
        p.get_by_text("Use a Nexprint model link", exact=False).wait_for()
        self.assertEqual(len(sites), 1)
        self.act("discover")
        p.fill("#search input", "https://nexprint.com/en/models/G6809973?junk=1")
        p.click("#search button")
        p.wait_for_selector("#nex-frame")
        self.assertEqual(
            p.locator("#nex-out").get_attribute("href"), "https://www.nexprint.com/en/models/G6809973"
        )
        self.act("nex-files")
        self.assertEqual(p.input_value("#nex-reference"), "https://www.nexprint.com/en/models/G6809973")
        with p.expect_file_chooser() as picker:
            self.act("nex-browse")
        bundle = io.BytesIO()
        with ZipFile(bundle, "w") as archive:
            archive.writestr("small/cube.stl", (ROOT / "samples/axis.stl").read_bytes())
            archive.writestr("comb.stl", (ROOT / "samples/comb.stl").read_bytes())
            archive.writestr("raw.gcode", "G28")
        picker.value.set_files(
            dict(name="parts.zip", mimeType="application/zip", buffer=bundle.getvalue())
        )
        p.wait_for_selector('[data-action="nex-part"]')
        self.assertEqual(p.locator('[data-action="nex-part"]').count(), 2)
        self.act("nex-part", "0")
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertEqual(p.locator("#slider").get_attribute("max"), "100")
        p.click('nav a[href="#library"]')
        self.act("filter", "category:Nexprint")
        self.act("local")
        self.assertEqual(
            p.locator("dialog a.link").get_attribute("href"),
            "https://www.nexprint.com/en/models/G6809973",
        )
        self.assertFalse(self.errors)

    def test_nexprint_inbox(self):
        p = self.p
        p.route(
            "https://www.nexprint.com/**", lambda r: r.fulfill(content_type="text/html", body="Catalog")
        )
        self.act("source", "nexprint")
        p.wait_for_selector("#nex-frame")
        inbox = Path(self.env["NEXPRINT_INBOX"])
        f = inbox / "Inbox example.stl"
        f.write_bytes((ROOT / "samples/axis.stl").read_bytes())
        os.utime(f, (1, 1))
        self.act("nex-inbox")
        self.act("nex-refresh")
        p.locator("#nex-items button").filter(has_text="Inbox example.stl").click()
        p.wait_for_selector("#fitmsg.good")
        self.assertTrue(f.exists())
        self.assertFalse(self.errors)

    def test_library_and_layout(self):
        p = self.p
        for width in [320, 375, 430, 768, 1024, 1420]:
            p.set_viewport_size({"width": width, "height": 800})
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)
        p.set_viewport_size({"width": 320, "height": 660})
        p.set_input_files("#upload", ROOT / "samples" / "comb.stl")
        p.wait_for_selector("#fitmsg.good")
        p.locator("summary").filter(has_text="Move").click()
        p.fill("#scale", "75")
        p.locator("#scale").blur()
        p.click('nav a[href="#library"]')
        p.wait_for_selector(".tile")
        self.act("favorite")
        p.wait_for_selector(".tile .loved")
        p.reload()
        self.act("filter", "favorites")
        p.wait_for_selector(".tile")
        self.assertIn("comb", p.locator(".tilename").first.inner_text().lower())
        p.click('nav a[href="#prepare"]')
        p.wait_for_selector("#fitmsg.good")
        self.assertEqual(p.locator("#scale").input_value(), "75")
        self.assertFalse(self.errors)

    def test_library_bottom_bar(self):
        p = self.p
        p.set_viewport_size({"width": 440, "height": 956})
        p.add_style_tag(content=":root{--safe:34px;--header:127px}header{padding-top:62px}")
        for sample in ("axis", "arc"):
            p.set_input_files("#upload", ROOT / "samples" / f"{sample}.stl")
            p.wait_for_selector("#fitmsg.good")
            nav = p.locator("nav").bounding_box()
            p.click('nav a[href="#library"]')
            p.wait_for_selector("#localQ")
        self.assertEqual(p.locator(".tile").count(), 2)
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        self.assertEqual(nav["y"] + nav["height"], 956)
        p.fill("#localQ", "nothing matches")
        p.locator("#localQ").blur()
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        p.fill("#localQ", "")
        self.act("filter", "sample")
        main = p.locator("#page")
        for width, height in [(440, 956), (320, 660), (390, 760)]:
            p.set_viewport_size({"width": width, "height": height})
            main.evaluate("e => e.scrollTop = e.scrollHeight")
            self.assertGreater(main.evaluate("e => e.scrollTop"), 0)
            self.assertEqual(p.evaluate("window.scrollY"), 0)
            nav = p.locator("nav").bounding_box()
            self.assertEqual(nav["y"] + nav["height"], height)
            tile = p.locator(".tile").last.bounding_box()
            self.assertLessEqual(tile["y"] + tile["height"], nav["y"])
        self.act("mf-browse")
        p.wait_for_selector('[data-action="connect-catalog"]')
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        self.assertEqual(main.evaluate("e => e.scrollTop"), 0)
        p.set_viewport_size({"width": 1024, "height": 800})
        self.assertLess(p.locator("nav").bounding_box()["y"], 150)
        self.assertFalse(self.errors)

    def test_phone_infill_and_supports(self):
        p = self.p
        p.set_viewport_size({"width": 320, "height": 700})
        self.act("sample", "axis")
        self.act("open-model")
        p.wait_for_selector("#fitmsg.good")
        self.assertEqual(p.inner_text("#infill-summary"), "15% infill")
        self.act("jump-infill")
        percent = p.locator("#infill-percent")
        pattern = p.locator('[data-option="pattern"]')
        self.assertGreaterEqual(percent.bounding_box()["y"], 65)
        pattern.select_option("grid")
        self.act("infill-value", "100")
        self.assertTrue(pattern.is_disabled())
        self.assertEqual(pattern.input_value(), "rectilinear")
        self.act("infill-value", "0")
        self.assertEqual(percent.input_value(), "0")
        self.assertTrue(pattern.is_disabled())
        p.locator("#infill-range").fill("33")
        self.assertEqual(pattern.input_value(), "grid")
        self.assertEqual(percent.input_value(), "33")
        for invalid in ("", "-1", "100.1", "101", "5.5"):
            percent.fill(invalid)
            self.assertFalse(percent.evaluate("el => el.validity.valid"))
        percent.fill("37")
        self.assertEqual(p.locator("#infill-range").input_value(), "37")
        self.assertEqual(p.inner_text("#infill-summary"), "37% infill")
        self.assertFalse(p.is_visible("#support-options"))
        self.act("support-mode", "on")
        self.act("support-type", "tree")
        p.check("#support-bed")
        p.reload()
        p.wait_for_selector("#fitmsg.good")
        self.assertTrue(p.is_checked("#support-bed"))
        self.assertEqual(
            p.locator('[data-action="support-type"][aria-pressed="true"]').inner_text(), "Tree"
        )
        self.act("support-mode", "off")
        self.assertFalse(p.is_visible("#support-options"))
        p.reload()
        p.wait_for_selector("#fitmsg.good")
        self.assertEqual(
            p.locator('[data-action="support-mode"][aria-pressed="true"]').inner_text(), "Off"
        )
        self.assertEqual(percent.input_value(), "37")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 320)
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        path = p.locator('a[download][href$="/download"]').get_attribute("href")
        code = p.request.get(self.url + path).text()
        for line in (
            "sparse_infill_density = 37%",
            "sparse_infill_pattern = grid",
            "enable_support = 0",
            "support_on_build_plate_only = 0",
        ):
            self.assertIn("; " + line, code)
        self.assertFalse(self.errors)

    def test_mobile_navigation_shell(self):
        p = self.p
        p.set_viewport_size({"width": 440, "height": 956})
        p.add_style_tag(content=":root{--safe:34px;--header:127px}header{padding-top:62px}")
        main = p.locator("#page")
        nav = p.locator("nav")

        def check_layout():
            height = p.viewport_size["height"]
            width = p.viewport_size["width"]
            box = nav.bounding_box()
            self.assertEqual(box, dict(x=0, y=height - 87, width=width, height=87))
            self.assertEqual(main.bounding_box()["height"], height - 87 - 127)
            self.assertEqual(main.bounding_box()["y"], 127)
            self.assertEqual(p.evaluate("window.scrollY"), 0)
            self.assertTrue(main.evaluate("e=>e.scrollWidth<=e.clientWidth"))
            self.assertEqual(p.evaluate("document.documentElement.scrollHeight"), height)

        for tab in ("jobs", "live", "prepare", "library", "discover", "settings"):
            with self.subTest(tab=tab):
                if tab == "settings":
                    self.act("settings")
                else:
                    p.click(f'nav a[href="#{tab}"]')
                p.wait_for_selector("body." + tab)
                self.assertEqual(main.evaluate("e=>e.scrollTop"), 0)
                check_layout()
                for width, height in [(320, 660), (390, 760), (768, 390), (440, 956)]:
                    p.set_viewport_size({"width": width, "height": height})
                    main.evaluate("el=>el.scrollTop=el.scrollHeight")
                    check_layout()
        self.assertGreater(main.evaluate("e=>e.scrollTop"), 0)
        p.click('nav a[href="#jobs"]')
        p.wait_for_selector("#jobs")
        p.set_viewport_size({"width": 1024, "height": 800})
        self.assertLess(nav.bounding_box()["y"], 100)
        self.assertFalse(self.errors)

    def test_home_screen_settings(self):
        p = self.p
        translucent = 'meta[name="apple-mobile-web-app-status-bar-style"][content="black-translucent"]'
        self.assertEqual(p.locator(translucent).count(), 0)
        self.act("settings")
        p.wait_for_selector("body.settings")
        main = p.locator("#page")
        # A 956-point screen can start below a 62-point system bar or include it in the web view.
        for height, top, bottom in [(894, 0, 34), (956, 62, 34), (736, 0, 0)]:
            with self.subTest(height=height):
                p.set_viewport_size(dict(width=440, height=height))
                style = p.add_style_tag(content=f":root{{--safe:{bottom}px}}header{{padding-top:{top}px}}")
                nav = p.locator("nav").bounding_box()
                self.assertAlmostEqual(nav["y"] + nav["height"], height, delta=0.5)
                self.assertEqual(main.evaluate("e => e.clientHeight"), height - top - 65 - 53 - bottom)
                targets = p.locator("nav a").evaluate_all(
                    "links => links.map(a => [a.clientHeight, Math.round(a.getBoundingClientRect().bottom)])"
                )
                self.assertEqual(targets, [[52, height - bottom]] * 5)
                main.evaluate("e => e.scrollTop = e.scrollHeight")
                last = p.locator('[data-action="logout"]').bounding_box()
                self.assertAlmostEqual(nav["y"] - last["y"] - last["height"], 16, delta=1)
                self.assertEqual(p.evaluate("window.scrollY"), 0)
                style.evaluate("e => e.remove()")
        # Simulate the full-height root before iOS expands the visible window on launch.
        p.add_style_tag(content=":root{height:956px;--safe:34px}header{padding-top:62px}")
        for height in (894, 956):
            p.set_viewport_size(dict(width=440, height=height))
            nav = p.locator("nav").bounding_box()
            self.assertAlmostEqual(nav["y"] + nav["height"], height, delta=0.5)
            self.assertEqual(main.evaluate("e => e.clientHeight"), height - 127 - 87)
        self.assertFalse(self.errors)

    def test_phone_overhang_warning(self):
        from tools.samples import shell, write_stl

        # A 50 mm square cap on a 10 mm post leaves a 20 mm cantilever on every side.
        def ring(r, z):
            return [(-r, -r, z), (r, -r, z), (r, r, z), (-r, r, z)]

        p = self.p
        model = Path(self.enterContext(tempfile.TemporaryDirectory())) / "overhang.stl"
        write_stl(model, shell([ring(5, 0), ring(5, 10), ring(25, 10), ring(25, 13)]))
        p.set_input_files("#upload", model)
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        warnings = p.locator("#page .slice-warning")
        self.assertEqual(warnings.count(), 1)
        message = warnings.inner_text()
        self.assertIn("cantilever", message)
        self.assertIn("support", message)
        self.assertNotIn("slicing_warning_non_critical", message)
        self.act("layer-edge", "first")
        p.get_by_text("Z 0.2 mm", exact=True).wait_for()
        p.reload()
        self.assertEqual(warnings.inner_text(), message)
        self.act("reslice")
        self.act("jump-infill")
        self.act("support-mode", "on")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        self.assertEqual(warnings.count(), 0)
        self.assertFalse(self.errors)

    def test_jobs_slice_warnings(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Workshop")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")

        def job(key, warnings):
            return dict(
                id=key,
                state="ready",
                title="Bracket",
                machine="k1max",
                created=1710000000,
                history=[],
                options={},
                progress=100,
                metrics=dict(
                    layers=1, time_seconds=240, grams=3, cost=0.08, filament_mm=900, warnings=warnings
                ),
            )

        messages = ["Floating regions on <img src=x>.\nEnable supports.", "Check " + "x" * 100]
        jobs = [job("new", messages), job("old", ["slicing_warning_non_critical"]), job("clean", [])]
        p.route("**/api/jobs", lambda r: r.fulfill(json=jobs))
        p.route("**/api/jobs/*/layer?*", lambda r: r.fulfill(json=dict(z=0.2, segments=[[1, 1, 4, 4]])))
        p.route("**/api/jobs/*/toolpaths", lambda r: r.fulfill(status=503, json={}))
        p.set_viewport_size({"width": 320, "height": 700})
        p.click('nav a[href="#jobs"]')
        p.wait_for_selector(".job-warnings")
        labels = p.locator(".job-warnings").all_inner_texts()
        self.assertEqual([label.strip() for label in labels], ["2 slice warnings", "1 slice warning"])
        self.act("job", "new")
        p.wait_for_selector("#slider")
        p.get_by_role("button", name="Single layer", pressed=True).wait_for()
        p.get_by_text("Z 0.2 mm", exact=True).wait_for()
        self.assertEqual(p.locator("#page .slice-warning").all_inner_texts(), messages)
        self.assertFalse(p.locator(".slice-warning img").count())
        self.assertLess(
            p.locator(".slice-warning").first.bounding_box()["y"],
            p.locator("#layer").bounding_box()["y"],
        )
        self.assertTrue(p.locator("#page").evaluate("e => e.scrollWidth <= e.clientWidth"))
        for action in ("upload", "start"):
            self.act("transfer", action)
            p.wait_for_selector("#transfer")
            self.assertEqual(p.locator("#sheet .slice-warning").all_inner_texts(), messages)
            self.assertTrue(p.locator("#sheet").evaluate("e => e.scrollWidth <= e.clientWidth"))
            if action == "start":
                self.assertTrue(p.locator("#transfer button").is_disabled())
            self.act("close")
        self.act("jobs")
        self.act("job", "old")
        self.assertIn("Edit & re-slice", p.inner_text("#page .slice-warning"))
        self.act("jobs")
        self.act("job", "clean")
        p.wait_for_selector("#slider")
        self.assertEqual(p.locator(".slice-warning").count(), 0)
        self.assertFalse(self.errors)

    def test_jobs_refresh(self):
        p = self.p
        p.set_viewport_size({"width": 440, "height": 956})
        p.add_style_tag(content=":root{--safe:34px;--header:127px}header{padding-top:62px}")
        data = []

        def job(i):
            return dict(
                id=str(i),
                state="ready",
                title=f"Plate {i}",
                machine="k1max",
                created=1710000000 - i,
                history=[],
                options=dict(filament="PETG"),
                progress=100,
            )

        p.route("**/api/jobs", lambda r: r.fulfill(json=data))
        p.click('nav a[href="#jobs"]')
        p.wait_for_selector("#jobs .empty")
        nav = p.locator("nav").bounding_box()
        data.append(job(1))
        p.wait_for_selector("#jobs .job")
        self.assertTrue(p.is_visible("#job-search"))
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        p.fill("#job-search", "no matches")
        p.wait_for_selector("#jobs .empty")
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        self.act("clear-jobs")
        data.extend(job(i) for i in range(2, 26))
        data[0].update(state="slicing", progress=20)
        p.wait_for_selector('#jobs progress[value="20"]')
        main = p.locator("#page")
        main.evaluate("el=>el.scrollTop=el.scrollHeight")
        self.assertGreater(main.evaluate("el=>el.scrollTop"), 0)
        last = p.locator('.job[data-v="25"]')
        pos = last.bounding_box()
        self.assertLessEqual(pos["y"] + pos["height"], nav["y"])
        original = last.element_handle()
        last.focus()
        data[0]["progress"] = 72
        p.wait_for_selector('#jobs progress[value="72"]')
        self.assertTrue(original.evaluate("e=>e.isConnected && e===document.activeElement"))
        self.assertEqual(last.bounding_box(), pos)
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        data.insert(0, job(26))
        p.wait_for_selector('.job[data-v="26"]')
        self.assertEqual(last.bounding_box(), pos)
        self.assertEqual(p.locator("#qbadge").inner_text(), "1")
        data.pop(0)
        p.wait_for_selector('.job[data-v="26"]', state="detached")
        self.assertTrue(original.evaluate("e=>e.isConnected && e===document.activeElement"))
        self.assertEqual(last.bounding_box(), pos)
        data.clear()
        p.wait_for_selector("#jobs .empty")
        self.assertFalse(p.is_visible("#job-search"))
        self.assertEqual(p.locator("nav").bounding_box(), nav)
        self.assertFalse(self.errors)

    def test_live_fullscreen_connection_loss(self):
        p = self.p
        port = local_port()
        sim = self.start(port, "/server/webcams/list", "tools.simulator", "--port", str(port))
        self.act("pick-printer")
        p.fill("[name=url]", sim)
        p.fill("[name=name]", "Test camera")
        p.click("#printer [type=submit]")
        p.wait_for_selector("#camera")
        self.act("full-cam")
        p.wait_for_selector("#feed.full")
        fullscreen = p.locator("#feed").bounding_box()
        for key, expected in dict(x=0, y=0, width=390, height=844).items():
            self.assertAlmostEqual(fullscreen[key], expected, delta=0.5)
        self.assertTrue(p.get_by_role("button", name="Exit fullscreen").is_visible())
        p.route(
            "**/api/printers/*/status", lambda r: r.fulfill(status=503, json={"detail": "Disconnected"})
        )
        p.wait_for_selector('#feed:has-text("Feed disconnected")')
        self.assertEqual(p.locator("#feed.full").count(), 0)
        p.click('nav a[href="#jobs"]')
        p.wait_for_selector("#jobs")
        self.assertFalse(self.errors)

    def test_expand_sliced_plate(self):
        p = self.p
        p.set_input_files("#upload", ROOT / "samples" / "axis.stl")
        p.wait_for_selector("#fitmsg.good")
        p.click("#slice")
        p.wait_for_selector("#slider", timeout=45000)
        p.get_by_text("Drag to orbit", exact=True).wait_for()
        p.get_by_text("Z 20 mm", exact=True).wait_for()
        self.assertEqual(p.locator("#slider").input_value(), "100")
        p.get_by_role("button", name="Expand slice preview").tap()
        p.wait_for_selector("#slice-dialog[open] #layer")
        for width, height in ((320, 660), (667, 375), (1280, 820)):
            p.set_viewport_size({"width": width, "height": height})
            box = p.locator("#layer").bounding_box()
            self.assertGreater(box["height"], height * 0.6)
            for selector in ("#slider", '[aria-label="Close expanded preview"]', '[aria-label="Last layer"]'):
                control = p.locator(selector).bounding_box()
                self.assertLessEqual(control["y"] + control["height"], height)
                self.assertLessEqual(control["x"] + control["width"], width)
        p.get_by_role("button", name="Bottom view").tap()
        self.act("slice-mode", "single")
        self.act("layer-edge", "first")
        p.get_by_text("Z 0.2 mm", exact=True).wait_for()
        self.act("slice-mode", "stack")
        p.get_by_role("button", name="Close expanded preview").tap()
        p.wait_for_selector(".studio #layer")
        self.assertEqual(p.locator("#slider").input_value(), "1")
        self.assertTrue(p.get_by_role("button", name="Bottom view", pressed=True).is_visible())
        self.act("layer-edge", "last")
        p.get_by_text("Z 20 mm", exact=True).wait_for()
        self.assertFalse(self.errors)

    def test_model_preview_and_mobile_actions(self):
        p = self.p
        p.set_viewport_size({"width": 440, "height": 956})
        p.add_style_tag(content=":root{--safe:34px;--header:127px}header{padding-top:62px}")
        p.set_input_files("#upload", ROOT / "samples" / "axis.stl")
        p.wait_for_selector("#fitmsg.good")

        def check_color(channel):
            # Check the visible model at the center of the bed, away from the swatches.
            for _ in range(5):
                with Image.open(io.BytesIO(p.locator("#model").screenshot())) as image:
                    rgb = image.getpixel((image.width // 2, image.height // 2))[:3]
                    if rgb[channel] > 100 and rgb[channel] > 1.5 * rgb[2 - channel]:
                        return
            self.fail(f"Missing or stale preview at the center of the bed: {rgb}")

        check_color(0)
        self.act("color", "#347de4")
        check_color(2)
        for screen in ("prepare", "review"):
            if screen == "review":
                p.click("#slice")
                p.wait_for_selector("#slider", timeout=45000)
                self.act("layer-edge", "first")
            draft = p.evaluate("localStorage.getItem('forge.draft')")
            p.get_by_role("button", name="Bottom view").tap()
            p.get_by_role("button", name="Bottom view", pressed=True).wait_for()
            if screen == "prepare":
                check_color(2)
            else:
                self.assertEqual(p.locator("#slider").input_value(), "1")
                self.act("step", 1)
                self.assertEqual(p.locator("#slider").input_value(), "2")
                self.assertTrue(p.get_by_role("button", name="Bottom view", pressed=True).is_visible())
            p.get_by_role("button", name="Top view").tap()
            p.get_by_role("button", name="Top view", pressed=True).wait_for()
            self.assertEqual(draft, p.evaluate("localStorage.getItem('forge.draft')"))
            for width, height in ((320, 660), (667, 375), (440, 956)):
                p.set_viewport_size({"width": width, "height": height})
                reset = p.get_by_role("button", name="Reset view").bounding_box()
                self.assertLessEqual(reset["x"] + reset["width"], width)
                for offset in ("0", "e.scrollHeight"):
                    p.locator("#page").evaluate(f"e=>e.scrollTop={offset}")
                    actions = p.locator(".actionbar").bounding_box()
                    self.assertEqual(actions["width"], width)
                    self.assertAlmostEqual(actions["y"] + actions["height"], height - 87, delta=0.5)
                    self.assertEqual(p.evaluate("window.scrollY"), 0)
        self.assertFalse(self.errors)
