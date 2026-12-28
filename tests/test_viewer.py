"""Optional browser regression tests. Set CHROMIUM_BIN or install Playwright Chromium."""

import io
import os
import unittest
from pathlib import Path

from PIL import Image

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ROOT = Path(__file__).resolve().parents[1]


def assets(route):
    """The UI and sample STL are real files. No network or printer is involved."""
    path = route.request.url.split(".test/", 1)[1]
    if path == "":
        route.fulfill(
            content_type="text/html",
            body="""
          <meta name=viewport content="width=device-width,initial-scale=1">
          <style>body { margin:0; background:#171717 } #box { height:250px; }</style>
          <div id="box"></div>
          <script type="module">
            import * as viewer from '/viewer.js'
            window.viewer=viewer
            window.model = (url='/comb.stl') => {
              window.v?.dispose()
              window.v=viewer.mountModel(document.querySelector('#box'),url)
              return v.ready
            }
          </script>""",
        )
    elif path == "viewer.js":
        route.fulfill(content_type="text/javascript", path=ROOT / "static/viewer.js")
    elif path == "comb.stl":
        route.fulfill(content_type="model/stl", path=ROOT / "samples/comb.stl")
    else:
        route.fulfill(content_type="model/stl", body=b"broken")


@unittest.skipUnless(sync_playwright, "Install Playwright for browser tests")
class ViewerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        executable = os.getenv("CHROMIUM_BIN") or driver.chromium.executable_path
        if not Path(executable).is_file():
            raise unittest.SkipTest("Chromium not installed")
        cls.browser = driver.chromium.launch(
            executable_path=executable,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        cls.addClassCleanup(cls.browser.close)

    def open(self, fallback=False):
        self.page = p = self.browser.new_page(
            viewport={"width": 350, "height": 700}, device_scale_factor=2, has_touch=True, is_mobile=True
        )
        self.addCleanup(p.close)
        self.errors = []
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        if fallback:
            p.add_init_script("""
              const get=HTMLCanvasElement.prototype.getContext
              HTMLCanvasElement.prototype.getContext=function(type,...args) {
                return type==='webgl2' ? null : get.call(this,type,...args)
              }""")
        p.route("**/*", assets)
        p.goto("https://viewer.test/")
        p.wait_for_function("typeof window.model === 'function'")
        return p

    def capture(self):
        self.page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        self.assertFalse(self.errors)
        return self.page.locator("#box").screenshot()

    def test_model_orbit_rotation_and_resize(self):
        p = self.open()
        self.assertTrue(p.evaluate("model()"))
        before = self.capture()
        dims = p.evaluate("v.bounds()")
        p.mouse.move(175, 110)
        p.mouse.down()
        p.mouse.move(115, 150, steps=3)
        p.mouse.up()
        self.assertNotEqual(before, self.capture())
        p.evaluate("v.reset()")
        self.assertEqual(before, self.capture())
        result = p.evaluate("v.update({rotate:[90,0,0],scale:1.5}); v.bounds()")
        for actual, expected in zip(result, [dims[0], dims[2], dims[1]]):
            self.assertAlmostEqual(actual, expected * 1.5, places=4)
        p.set_viewport_size({"width": 520, "height": 700})
        self.capture()
        self.assertEqual(p.locator("canvas").first.evaluate("c=>[c.width,c.height]"), [1040, 500])
        p.evaluate("v.dispose()")
        self.assertEqual(p.locator("canvas").count(), 0)

    def test_touch_pinch_changes_camera_without_resizing_print(self):
        p = self.open()
        self.assertTrue(p.evaluate("model()"))
        dims = p.evaluate("v.bounds()")
        before = self.capture()
        cdp = p.context.new_cdp_session(p)

        def gesture(kind, radius):
            points = (
                [{"id": 1, "x": 175 - radius, "y": 126}, {"id": 2, "x": 175 + radius, "y": 126}]
                if radius
                else []
            )
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

        gesture("touchStart", 40)
        gesture("touchMove", 80)
        gesture("touchEnd", 0)
        self.assertNotEqual(before, self.capture())
        self.assertEqual(dims, p.evaluate("v.bounds()"))

    def test_bottom_view_and_orbit_below_bed(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                p = self.open(fallback=fallback)
                self.assertTrue(p.evaluate("model()"))
                dims = p.evaluate("v.bounds()")
                p.evaluate("v.view('top')")
                top = self.capture()
                p.evaluate("v.view('bottom')")
                bottom = self.capture()
                # The comb's center slot opens upward from above and downward from below.
                for shot, solid, slot in [(top, .55, .45), (bottom, .45, .55)]:
                    with Image.open(io.BytesIO(shot)) as im:
                        self.assertGreater(im.getpixel((im.width // 2, int(im.height * solid)))[0], 150)
                        self.assertLess(im.getpixel((im.width // 2, int(im.height * slot)))[0], 100)
                self.assertEqual(p.locator("canvas:visible").count(), 1)
                p.evaluate("v.view('front')")
                p.mouse.move(175, 220)
                p.mouse.down()
                p.mouse.move(175, 20, steps=3)
                p.mouse.up()
                self.assertEqual(bottom, self.capture())
                self.assertEqual(p.locator("canvas:visible").count(), 1)
                self.assertEqual(dims, p.evaluate("v.bounds()"))
                p.evaluate("v.view('top')")
                self.assertEqual(top, self.capture())

    def test_sliced_plate_orbit_pinch_and_layer_cutaway(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                p = self.open(fallback=fallback)
                p.evaluate("""window.v=viewer.mountLayer(document.querySelector('#box'),{
                  layers:2, index:1, lineWidth:1,
                  stack:new Float32Array([2,0,1,1,2,2, 20,20,36,20,0,1, 20,36,36,36,1,2]).buffer
                })""")
                iso = self.capture()
                p.mouse.move(160, 100)
                p.mouse.down()
                p.mouse.move(90, 165, steps=3)
                p.mouse.up()
                rotated = self.capture()
                self.assertNotEqual(iso, rotated)
                cdp = p.context.new_cdp_session(p)
                for kind, xs in (
                    ("touchStart", [120, 190]),
                    ("touchMove", [105, 245]),
                    ("touchEnd", []),
                ):
                    points = [{"id": i, "x": x, "y": 125} for i, x in enumerate(xs, 1)]
                    cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
                self.assertNotEqual(rotated, self.capture())
                p.evaluate("v.reset()")
                self.assertEqual(iso, self.capture())
                p.evaluate("v.view('top')")

                def visible_paths():
                    with Image.open(io.BytesIO(self.capture())) as im:
                        return [
                            im.getpixel((im.width // 2, int(im.height * y)))[0] > 130
                            for y in (0.115, 0.885)
                        ]

                self.assertEqual(visible_paths(), [True, True])
                p.evaluate("v.update({index:0,segments:null})")
                self.assertEqual(visible_paths(), [False, True])
                p.evaluate("v.update({index:1,z:2,segments:[[20,36,36,36]],single:true})")
                self.assertEqual(visible_paths(), [True, False])
                p.evaluate("v.update({single:false}); v.view('bottom')")
                self.assertEqual(visible_paths(), [True, True])
                p.evaluate("v.dispose()")
                self.assertEqual(p.locator("canvas").count(), 0)

    def test_layer_bottom_flips_y_and_survives_layer_changes(self):
        p = self.open()
        p.evaluate("""window.v=viewer.mountLayer(document.querySelector('#box'),{
          segments:[[100,100,120,100],[100,100,100,120]],lineWidth:1
        })""")
        # The horizontal leg of this L changes sides, the vertical leg stays on the left.
        def edges():
            with Image.open(io.BytesIO(self.capture())) as im:
                return [
                    im.getpixel((int(im.width * x), int(im.height * y)))[0] > 150
                    for x, y in [(.5, .115), (.5, .885), (.225, .5), (.775, .5)]
                ]

        self.assertEqual(edges(), [False, True, True, False])
        p.evaluate("v.view('bottom')")
        self.assertEqual(edges(), [True, False, True, False])
        p.evaluate("v.update({segments:[[100,100,120,100]]})")
        self.assertEqual(edges(), [True, False, False, False])
        p.locator("[role=application]").press("Home")
        self.assertEqual(edges(), [False, True, False, False])

    def test_canvas_fallback_and_stale_load(self):
        p = self.open(fallback=True)
        self.assertFalse(p.evaluate("model('/broken.stl')"))
        self.assertIn("unavailable", p.locator("[role=status]").inner_text())
        self.assertFalse(p.evaluate("model(); v.dispose(); v.ready"))
        self.assertTrue(p.evaluate("model()"))
        self.capture()
        self.assertEqual(p.locator("canvas").count(), 1)
        self.assertGreater(
            p.locator("canvas").evaluate("""c=>{
          const a=c.getContext('2d').getImageData(0,0,c.width,c.height).data
          let count=0
          for (let i=0;i<a.length;i+=4) if(a[i]>110 && a[i+2]<100) count++
          return count
        }"""),
            1000,
        )

    def test_layer_warnings_and_pan(self):
        p = self.open()
        p.evaluate("""window.v=viewer.mountLayer(document.querySelector('#box'),{width:220,depth:220})
          v.update({segments:[[105,95,113,115],[113,115,100,113]]})""")
        before = self.capture()
        self.assertTrue(p.locator("[role=status]").is_hidden())
        p.locator("[role=application]").press("ArrowLeft")
        self.assertNotEqual(before, self.capture())
        p.evaluate("v.fitBed();v.update({segments:[[-1,90,40,103]],simplified:true})")
        warning = p.locator("[role=status]").inner_text()
        self.assertIn("past the bed", warning)
        self.assertIn("Simplified", warning)
        p.evaluate("v.dispose()")
        self.assertEqual(p.locator("canvas").count(), 0)
