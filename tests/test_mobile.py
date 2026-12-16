"""Phone-sized Chromium to real OrcaSlicer to a local Moonraker simulator."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from app import orca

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
        exe = os.getenv("CHROMIUM_BIN") or pw.chromium.executable_path
        if not Path(exe).exists():
            self.skipTest("Install Playwright Chromium")
        browser = pw.chromium.launch(
            executable_path=exe,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        self.addCleanup(browser.close)
        folder = self.enterContext(tempfile.TemporaryDirectory())
        allowed = ("PATH", "ORCA_BIN", "HOME", "LD_LIBRARY_PATH", "TMPDIR", "LANG", "PYTHONPATH")
        self.env = {k: os.environ[k] for k in allowed if k in os.environ}
        self.env.update(FORGESLICE_DATA=folder, FORGESLICE_PASSWORD="local-forge-test")
        app_port = local_port()
        self.url = self.start(app_port, "/health", "uvicorn", "app.main:app", "--port", str(app_port))
        self.p = p = browser.new_page(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
        )
        self.addCleanup(p.close)
        self.errors = []
        p.on("pageerror", lambda err: self.errors.append(str(err)))
        p.set_default_timeout(10000)
        p.goto(self.url)
        p.fill("[name=password]", self.env["FORGESLICE_PASSWORD"])
        p.click("#login button")
        p.wait_for_selector(".hero")

    def act(self, action, val=None):
        self.p.locator(
            f'[data-action="{action}"]' + (f'[data-v="{val}"]' if val is not None else "")
        ).first.click()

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
        self.act("step", "1")
        p.get_by_text("Z 0.4 mm", exact=True).wait_for()
        self.act("transfer", "upload")
        p.click("#transfer button")
        p.wait_for_selector("#transfer", state="hidden")
        self.act("transfer", "start")
        self.assertTrue(p.locator("#transfer button").is_disabled())
        self.assertTrue(p.locator("#transfer").is_visible())
        for box in p.locator("#transfer input").all():
            box.check()
        p.click("#transfer button")
        self.act("control", "pause")
        self.act("control", "resume")
        self.act("confirm")
        self.act("control", "cancel")
        self.act("confirm")
        p.wait_for_selector("[data-v=pause]", state="hidden")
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
        p.reload()
        self.act("filter", "favorites")
        p.wait_for_selector(".tile")
        self.assertIn("comb", p.locator(".tilename").first.inner_text().lower())
        p.click('nav a[href="#prepare"]')
        p.wait_for_selector("#fitmsg.good")
        self.assertEqual(p.locator("#scale").input_value(), "75")
        self.assertFalse(self.errors)
