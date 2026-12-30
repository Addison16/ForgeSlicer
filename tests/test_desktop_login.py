"""Only disposable requests. No Bambu account, OAuth server or real printer."""

import asyncio
import os
import socket
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import desktop_login as login

URL = "https://bambulab.com/sign-in?to=https%3A%2F%2Fbambulab.com%2Fsign-in%2Fcallback%3Fredirect_url%3Dhttp%253A%252F%252Flocalhost%253A40888"


class BrowserSignIn(unittest.IsolatedAsyncioTestCase):
    def test_only_login_pages(self):
        google = (
            "https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=https%3A%2F%2Fbambulab.com%2Fcb"
        )
        self.assertTrue(login.browser_url(URL))
        self.assertTrue(login.browser_url(google))
        for url in (
            "https://bambulab.com/help?x=1",
            URL.replace("https:", "http:"),
            URL.replace("bambulab.com/", "bambulab.com.invalid/"),
            URL.replace("bambulab.com/", "user@bambulab.com/"),
            URL + "&to=https://example.org",
            URL + "&access_token=never",
            URL.replace("localhost", "example.org"),
            "https://bambulab.com/sign-in?to=https://example.org",
            URL + "\n",
            URL + "#fragment",
            URL + "\\bad",
            "file:///etc/passwd",
            None,
            google + "&redirect_uri=https://untrusted.invalid",
            google.replace("bambulab.com", "untrusted.invalid"),
        ):
            self.assertFalse(login.browser_url(url))

    def test_port_belongs_to_orca(self):
        real_readlink = os.readlink
        exe = Path(f"/proc/{os.getpid()}/exe")

        def pretend_orca(path):
            return "/opt/orca/bin/orca-slicer" if path == exe else real_readlink(path)

        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            first.listen()
            port = first.getsockname()[1]
            url = URL.replace("40888", str(port))
            self.assertIsNone(login.orca_port(os.getpid(), url))
            with patch.object(os, "readlink", pretend_orca):
                self.assertEqual(login.orca_port(os.getpid(), url), port)
                second.bind(("127.0.0.1", 0))
                second.listen()
                self.assertIsNone(
                    login.orca_port(os.getpid(), "https://bambulab.com/sign-in?state=opaque")
                )
                self.assertEqual(login.orca_port(os.getpid(), url), port)
                first.close()
                self.assertIsNone(login.orca_port(os.getpid(), url))

    async def test_controller_expiry_cancel_and_replay(self):
        with (
            patch.object(login, "orca_port", return_value=40888),
            patch.object(login, "deliver", return_value=True) as send,
        ):
            for action in ("cancel", "finish", "expire"):
                current = login.Login(URL, "123", 40888)
                start = {"owner": "first", "action": "open"}
                info = await current.handle(start)
                self.assertEqual(info["url"], URL)
                self.assertFalse(await current.handle(dict(start, owner="second")))
                body = dict(start, action="finish", ticket="test-ticket", attempt=current.attempt)
                self.assertFalse(await current.handle(dict(body, owner="second")))
                self.assertFalse(await current.handle(dict(body, attempt="other")))
                if action == "expire":
                    current.expires -= login.TTL
                    self.assertFalse(await current.handle(start))
                else:
                    self.assertTrue(await current.handle(dict(body, action=action)))
                self.assertFalse(await current.handle(body))
                self.assertFalse(await current.handle(start))
            send.assert_called_once_with(40888, "test-ticket")

    async def test_wire_protocol(self):
        current = login.Login(URL, "123", 40888)
        tasks = []
        connect = asyncio.open_unix_connection

        async def pair(path, *, limit):
            a, b = socket.socketpair()
            tasks.append(asyncio.create_task(current.client(*await connect(sock=b))))
            return await connect(sock=a, limit=limit)

        with (
            patch.object(asyncio, "open_unix_connection", pair),
            patch.object(login, "orca_port", return_value=40888),
            patch.object(login, "deliver", return_value=True) as send,
        ):
            start = {"owner": "phone", "action": "open"}
            response = await login.request(Path("wire"), start)
            self.assertEqual(response["url"], URL)
            body = dict(start, action="finish", ticket="example.ticket", attempt=response["attempt"])
            self.assertEqual(await login.request(Path("wire"), body), {"accepted": True})
            self.assertEqual(await login.request(Path("wire"), body), {})
            send.assert_called_once_with(40888, "example.ticket")
            await asyncio.gather(*tasks)

    async def test_wire(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pending = login.Login(URL, "123", 40888)
            task = asyncio.create_task(pending.serve(root))
            try:
                for _ in range(30):
                    if task.done():
                        try:
                            task.result()
                        except PermissionError:
                            self.skipTest("Local Unix sockets unavailable")
                    if (root / login.SOCKET).is_socket():
                        break
                    await asyncio.sleep(0.01)
                msg = {"action": "open", "owner": "browser"}
                state = await login.request(root, msg)
                self.assertEqual(state["url"], URL)
                self.assertEqual(
                    await login.request(root, dict(msg, action="cancel", attempt=state["attempt"])),
                    {"cancelled": True},
                )
                await asyncio.wait_for(task, 1)
                self.assertFalse(list(root.iterdir()))
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def test_orca_redirect_is_never_followed(self):
        seen = []

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header(
                    "Location",
                    "https://bambulab.com?result=" + ("success" if len(seen) == 1 else "fail"),
                )
                self.end_headers()

        with HTTPServer(("127.0.0.1", 0), Callback) as server:
            port = server.server_port
            self.assertFalse(login.deliver(port, "invalid&code=test"))
            for expected in (True, False):
                thread = Thread(target=server.handle_request, daemon=True)
                thread.start()
                self.assertEqual(login.deliver(port, "aB+=_10.test"), expected)
                thread.join(2)
            self.assertEqual(len(seen), 2)
            self.assertEqual(
                parse_qs(urlsplit(seen[0]).query),
                {"ticket": ["aB+=_10.test"], "redirect_url": ["https://bambulab.com"]},
            )
