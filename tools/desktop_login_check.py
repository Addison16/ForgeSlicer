"""Disposable sign-in target inside the CI studio. No credentials or external requests."""

import asyncio
import ctypes as ct
import importlib.machinery
import importlib.util
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

# Load exactly the handler installed by the image. The synthetic window replaces
# Bambu's Login, leaving the real setup wizard and account untouched.
assert subprocess.check_output(["xdg-mime", "query", "default", "x-scheme-handler/https"]).strip() == b"forge-login.desktop"
loader = importlib.machinery.SourceFileLoader("handler", "/opt/forge-login")
handler = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(handler)

gtk = ct.CDLL("libgtk-3.so.0")
gtk.gtk_init(None, None)
for name in ("gtk_window_new", "gtk_box_new", "gtk_entry_new", "gtk_button_new_with_label"):
    getattr(gtk, name).restype = ct.c_void_p
gtk.gtk_entry_get_text.restype = ct.c_char_p
window = ct.c_void_p(gtk.gtk_window_new(0))
gtk.gtk_window_set_title(window, b"Login")
gtk.gtk_window_set_default_size(window, 400, 340)
box = ct.c_void_p(gtk.gtk_box_new(1, 0))
gtk.gtk_container_add(window, box)
entry = ct.c_void_p(gtk.gtk_entry_new())
button = ct.c_void_p(gtk.gtk_button_new_with_label(b"Test sign-in"))
gtk.gtk_box_pack_start(box, entry, 1, 1, 0)
gtk.gtk_box_pack_start(box, button, 1, 1, 0)
clicked = False


@ct.CFUNCTYPE(None, ct.c_void_p, ct.c_void_p)
def click(widget, data):
    global clicked
    clicked = gtk.gtk_entry_get_text(entry) == b"Forge+7!"


gtk.g_signal_connect_data(button, b"clicked", click, None, None, 0)
gtk.gtk_widget_show_all(window)
gtk.gtk_window_present(window)
deadline = time.monotonic() + 40
while not clicked:
    assert time.monotonic() < deadline, "Expected the phone to type the sample text and press the test button"
    gtk.gtk_main_iteration_do(0)
    time.sleep(0.005)


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert parse_qs(urlsplit(self.path).query)["ticket"] == ["disposable.ticket"]
        self.send_response(302)
        self.send_header("Location", "https://bambulab.com?result=success")
        self.end_headers()


with HTTPServer(("127.0.0.1", 0), Callback) as server:
    Thread(target=server.handle_request, daemon=True).start()
    # Only this test process substitutes the callback listener for Orca's.
    handler.orca_port = lambda pid, url: server.server_port
    login = handler.Login("https://bambulab.com/sign-in?source=portal", "test", server.server_port)
    asyncio.run(asyncio.wait_for(login.serve(Path("/wire")), 30))
    assert login.done.is_set()
