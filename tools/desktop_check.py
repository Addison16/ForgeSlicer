"""CI only. Exercise the real desktop in an isolated, empty Compose project."""

import secrets
import subprocess
import time

from playwright.sync_api import expect, sync_playwright


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", "--profile", "studio", *args], text=True
    ).strip()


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
    # Reuse the actual noVNC canvas without sending clicks or credentials to Orca.
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("[data-action=studio]")
    page.click("[data-action=bambu-account]")
    expect(page.locator("#desk-coach")).to_contain_text("Bambu Lab")
    if page.locator('[data-action=bambu-step][data-v=home]').count():
        page.click('[data-action=bambu-step][data-v=home]')
    page.wait_for_function("""() => {
        const box = document.querySelector('#desktop-view canvas').getBoundingClientRect()
        return box.width > innerWidth * 2 && Math.abs(box.left) < 2
    }""")
    page.click('[data-action=bambu-step][data-v=login]')
    page.wait_for_function("""() => {
        const box = document.querySelector('#desktop-view canvas').getBoundingClientRect()
        return box.left < 0 && Math.abs(box.left + box.width/2 - innerWidth/2) < 2
    }""")
    page.click("[data-action=guide-end]")
    expect(page.locator("#desk-status")).to_have_text("Orca desktop")
    page.click("[data-action=exchange]")
    page.wait_for_selector("[data-action=exchange].wide")
    page.click("[data-action=close]")
    page.click("[data-action=leave-studio]")
    page.wait_for_selector("#systems")
    assert not errors, errors
    browser.close()
    time.sleep(2)
    print("Phone connected to the real Orca desktop, received pixels and disconnected.")
