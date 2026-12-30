"""CI only. Exercise real desktops with disposable Compose and standalone storage."""

import os
import secrets
import subprocess
import time
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", "--profile", "studio", *args], text=True
    ).strip()


def expect_pixels(page):
    page.wait_for_function(
        """() => {
      const canvas=document.querySelector('#desktop-view canvas')
      if (!canvas || canvas.width < 1000) return false
      const pixels=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data
      const colors=new Set()
      for(let j=0;j<pixels.length;j+=112)colors.add(pixels[j])
      return colors.size > 12
    }""",
        timeout=30000,
    )


def check_wizard(page):
    """A certificate prompt can show real pixels while blocking all setup."""
    expect(page.locator("#desk-coach")).to_contain_text("setup wizard", timeout=30000)
    expect(page.locator('[data-action="guide-key"]')).to_have_count(0)
    page.wait_for_selector('#desk-surface[data-focus="wizard"]')
    state = page.request.get(urljoin(page.url, "/api/studio/plugins")).json()
    assert state.get("dialog") == "wizard", state.get("dialog")
    print(f"Checking setup wizard at {state['bounds']}", flush=True)
    page.wait_for_function("""([x,y,w,h]) => {
        const box = document.querySelector('#desktop-view canvas').getBoundingClientRect()
        const view = document.querySelector('#desktop-view').getBoundingClientRect()
        return box.width > 0 && box.left + box.width*x/1360 >= view.left - 2 &&
            box.top + box.height*y/864 >= view.top - 2 &&
            box.left + box.width*(x+w)/1360 <= view.right + 2 &&
            box.top + box.height*(y+h)/864 <= view.bottom + 2
    }""", arg=state["bounds"])


def check_browser_login(page):
    """Send real taps and keys through noVNC into a disposable GTK form."""
    script = Path(__file__).with_name("desktop_login_check.py").read_text()
    with subprocess.Popen(
        ["docker", "compose", "exec", "-T", "-e", "DISPLAY=:9", "-e", "HOME=/studio",
         "studio", "python", "-I", "-c", script],
    ) as fixture:
        try:
            page.wait_for_selector('#desk-surface[data-focus="login"]', timeout=15000)
            state = page.request.get(urljoin(page.url, "/api/studio/plugins")).json()
            assert state.get("dialog") == "login"
            x, y, width, height = state["bounds"]
            assert 380 <= width <= 430 and 320 <= height <= 420

            def tap(row):
                canvas = page.locator("#desktop-view canvas").bounding_box()
                page.touchscreen.tap(
                    canvas["x"] + canvas["width"] * (x + width / 2) / 1360,
                    canvas["y"] + canvas["height"] * (y + row * height) / 864,
                )

            tap(0.32)
            expect(page.locator("#desk-type")).to_be_focused()
            page.keyboard.insert_text("Forge+7!")
            tap(0.78)
            page.wait_for_selector("#bambu-open", timeout=12000)
            expect(page.locator("#bambu-open")).to_have_attribute("href", "https://bambulab.com/sign-in?source=portal")
            # Never follow the link. Exercise the one-time return with a local fixture.
            port = page.locator("#bambu-return").evaluate("el => el.portNumber")
            page.fill("#bambu-return", f"http://localhost:{port}/?ticket=disposable.ticket")
            with page.expect_response("**/api/studio/bambu-login") as done:
                page.click("[data-action=bambu-finish]")
            assert done.value.json() == {"accepted": True}
            expect(page.locator("#bambu-return")).to_have_count(0)
            assert fixture.wait(timeout=8) == 0
        finally:
            if fixture.poll() is None:
                fixture.terminate()
    check_wizard(page)
    print("Bambu phone tap, typing, button and test callback passed through the packaged desktop.")


def blocked_websocket(browser, password):
    """Require real noVNC pixels and Bambu guidance with the upgrade blocked."""
    page = browser.new_page(viewport={"width": 440, "height": 956}, is_mobile=True, has_touch=True)
    page.add_init_script("localStorage.setItem('forge.featured', 'false')")
    # Send only the WebSocket to an unhandled path for a real failed handshake.
    page.add_init_script("""window.WebSocket = class extends WebSocket {
        constructor(url, protocols) {
            const target = new URL(url)
            if (target.pathname === '/api/studio/screen') target.pathname = '/blocked-upgrade'
            super(target.href, protocols)
        }
    }""")
    url = "http://127.0.0.1:8486"
    page.goto(url)
    page.fill("[name=password]", password)
    page.click("#login [type=submit]")
    page.click("[data-action=settings]")
    with page.expect_response("**/api/studio/relay/open") as opened:
        page.click("[data-action=bambu-account]")
    assert opened.value.status == 200
    expect(page.locator("#desk-status")).to_have_text("Orca desktop", timeout=20000)
    expect(page.locator("#desk-coach")).to_contain_text("Bambu Lab")
    expect_pixels(page)
    check_wizard(page)
    check_browser_login(page)
    assert page.request.get(url + "/api/updates").json()["studio_state"] == "busy"
    with page.expect_response("**/api/studio/relay/close") as closed:
        page.click("[data-action=leave-studio]")
    assert closed.value.status == 204
    assert page.request.get(url + "/api/updates").json()["studio_state"] == "ready"
    page.close()
    print("WebKit opened the Bambu guide and real Orca screen without WebSockets.")


def standalone(browser):
    password = secrets.token_urlsafe(24)
    container = subprocess.check_output(
        [
            "docker", "run", "--rm", "-d", "--init", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true", "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777,size=512m",
            "-v", "/data", "-e", "FORGESLICE_PASSWORD", "-p", "127.0.0.1::8486", "forgeslice:local",
        ],
        env={**os.environ, "FORGESLICE_PASSWORD": password},
        text=True,
    ).strip()
    try:
        addr = subprocess.check_output(["docker", "port", container, "8486/tcp"], text=True).strip()
        url = "http://" + addr
        for _ in range(60):
            try:
                with urlopen(url + "/health", timeout=2):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise AssertionError("Standalone server did not start")
        page = browser.new_page(viewport={"width": 440, "height": 956}, is_mobile=True, has_touch=True)
        page.add_init_script("localStorage.setItem('forge.featured', 'false')")
        page.goto(url)
        page.fill("[name=password]", password)
        page.click("#login [type=submit]")
        page.click("[data-action=settings]")
        state = page.request.get(url + "/api/updates").json()
        assert not state["studio"] and state["studio_state"] in ("shared", "builtin"), state["studio_state"]
        print("Testing single-container startup in", state["studio_state"], "mode", flush=True)
        page.click("[data-action=bambu-account]")
        if state["studio_state"] == "shared":
            page.click("[data-action=start-shared]")
        page.wait_for_selector("#desk-status, [data-action=start-studio], .desktop-status:has-text('couldn’t start')", timeout=155000)
        assert not page.locator(".desktop-status").count(), page.locator(".desktop-status").inner_text()
        expect(page.locator("#desk-status")).to_have_text("Orca desktop", timeout=20000)
        expect(page.locator("#desk-coach")).to_contain_text("Bambu Lab")
        expect_pixels(page)
        check_wizard(page)
        assert page.request.get(url + "/api/updates").json()["studio_state"] == "busy"
        page.click("[data-action=leave-studio]")
        page.wait_for_selector("#systems")
        # Age the initial marker. A live desktop must refresh it without any Docker health check.
        subprocess.check_call(["docker", "exec", container, "sh", "-ec",
                               "test -d /data/desktop && touch -d @1 /tmp/orca-wire-*/ready"])
        for _ in range(15):
            time.sleep(1)
            if not subprocess.call(["docker", "exec", container, "sh", "-ec",
                                    'test "$(stat -c %Y /tmp/orca-wire-*/ready)" -gt 1']):
                break
        else:
            raise AssertionError("Missing desktop heartbeat")
        assert page.request.get(url + "/api/updates").json()["studio_state"] == "ready"
        page.close()
        print("Phone launched bundled Orca, received pixels and opened Bambu setup. Heartbeat verified.")
    except Exception:
        subprocess.run(["docker", "logs", "--tail", "30", container], check=False)
        raise
    finally:
        subprocess.run(["docker", "rm", "-f", container], check=False)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("localStorage.setItem('forge.featured', 'false')")
    page.goto("http://127.0.0.1:8486")
    page.fill("[name=setup_code]", compose("exec", "-T", "forgeslice", "cat", "/data/setup-code"))
    password = secrets.token_urlsafe(24)
    page.fill("[name=password]", password)
    page.fill("[name=confirm_password]", password)
    page.click("#login [type=submit]")
    page.click("[data-action=settings]")
    page.click("[data-action=studio]")
    expect(page.locator("#plugin-list")).to_contain_text("All desktop accounts", timeout=15000)
    # This file is only a comment. Verify both sides of the shared folder.
    with page.expect_file_chooser() as chooser:
        page.click("[data-action=stage-plugin]")
    chooser.value.set_files(
        {"name": "staging_test.py", "mimeType": "text/plain", "buffer": b"# review test"}
    )
    page.wait_for_selector(".fingerprint")
    page.click("[data-action=confirm-plugin]")
    expect(page.locator(".setup-line")).to_have_text("/exchange/staging_test.py")
    assert compose("exec", "-T", "studio", "cat", "/exchange/staging_test.py") == "# review test"
    page.click("[data-action=connect-studio]")
    expect(page.locator("#desk-status")).to_have_text("Orca desktop", timeout=20000)
    expect_pixels(page)
    page.set_viewport_size({"width": 320, "height": 640})
    page.wait_for_function("""() => [...document.querySelectorAll('.studio-bar')].every(
        bar => bar.getBoundingClientRect().right <= window.innerWidth && bar.scrollWidth <= bar.clientWidth
    )""")
    expect(page.locator("#desk-coach")).to_contain_text("Choose a local file")
    page.click('[data-action=guide-step][data-v="1"]')
    expect(page.locator("#desk-coach")).to_contain_text("/exchange/staging_test.py")
    page.click("[data-action=studio]")
    page.click("[data-action=plugin-help][data-v=cloud]")
    page.click("[data-action=connect-studio][data-v=cloud]")
    expect(page.locator("#desk-coach")).to_contain_text("Sign in inside Orca")
    expect(page.locator("#desk-status")).to_have_text("Orca desktop")
    page.click("[data-action=zoom]")
    page.set_viewport_size({"width": 844, "height": 390})
    page.click("[data-action=zoom]")
    page.click("[data-action=guide-end]")
    # A fresh profile starts behind the real Orca setup wizard. Verify both
    # views on noVNC without selecting a region or approving any plug-in.
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("[data-action=studio]")
    page.click("[data-action=bambu-account]")
    check_wizard(page)
    page.tap('[data-action=bambu-step][data-v=next]')
    page.wait_for_function("""() =>
        document.querySelector('#desktop-view canvas').getBoundingClientRect().width > innerWidth*2
    """)
    page.tap('[data-action=bambu-step][data-v=setup]')
    check_wizard(page)
    check_browser_login(page)
    page.click("[data-action=guide-end]")
    expect(page.locator("#desk-status")).to_have_text("Orca desktop")
    page.click("[data-action=exchange]")
    page.wait_for_selector("[data-action=exchange].wide")
    page.click("[data-action=close]")
    page.click("[data-action=leave-studio]")
    page.wait_for_selector("#systems")
    assert not errors, errors
    page.close()
    webkit = pw.webkit.launch()
    blocked_websocket(webkit, password)
    webkit.close()
    standalone(browser)
    browser.close()
    time.sleep(2)
    print("Phone connected to the real Orca desktop, received pixels and disconnected.")
