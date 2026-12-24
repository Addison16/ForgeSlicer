"""Turn a Bambu RTSPS camera into JPEG frames for the same-origin camera relay.

FFmpeg cannot pin a certificate, so it never dials the printer. It connects to a one-use
loopback port that is bridged into a TLS session the caller has already verified.
"""

import asyncio
import contextlib
import io
import re
import threading
import time
from urllib.parse import urlsplit

INTERVAL = 0.5  # Two pictures a second keep a small server responsive.
WIDTH = 1280
_DEFAULT = "/streaming/live/1"


def stream_path(address) -> str:
    """Path from the printer's status report. Its host, port and any login are ignored."""
    try:
        path = urlsplit(address).path if isinstance(address, str) else ""
    except ValueError:
        path = ""
    return path if re.fullmatch(r"/[A-Za-z0-9_./-]{1,120}", path) else _DEFAULT


def _decode(url, stop, publish):
    """Blocking FFmpeg work for one viewer. Runs in a thread until the bridge closes."""
    import av  # Loaded on first use. Most installations never open this camera.

    options = {"rtsp_transport": "tcp", "fflags": "nobuffer", "probesize": "500000"}
    with av.open(url, options=options, timeout=(12, 12)) as source:
        video = source.streams.video[0]
        video.codec_context.thread_type = "SLICE"  # Frame threading delays a live picture.
        due = 0
        for frame in source.decode(video):
            if stop.is_set():
                return
            if time.monotonic() < due:
                continue
            due = time.monotonic() + INTERVAL
            width = min(WIDTH, frame.width) & ~1
            height = round(frame.height * width / frame.width) & ~1
            out = io.BytesIO()
            frame.reformat(width, height).to_image().save(out, "JPEG", quality=80)
            publish(out.getvalue())


async def frames(reader, writer, path: str, user: str, code: str):
    """Yield JPEG frames from a verified TLS session. Raises OSError when the video stops."""
    loop = asyncio.get_running_loop()
    stop = threading.Event()
    latest = asyncio.Queue(1)
    pumps = []

    async def copy(source, target):
        try:
            while data := await source.read(65536):
                target.write(data)
                await target.drain()
        except OSError:
            pass
        finally:
            target.close()

    async def accept(local_reader, local_writer):
        if pumps:
            local_writer.close()
            return
        pumps.extend(
            (
                asyncio.create_task(copy(local_reader, writer)),
                asyncio.create_task(copy(reader, local_writer)),
            )
        )

    def offer(item):
        if latest.full():
            latest.get_nowait()  # Drop a stale picture for a slow viewer.
        latest.put_nowait(item)

    def publish(item):
        with contextlib.suppress(RuntimeError):  # The loop may close during shutdown.
            loop.call_soon_threadsafe(offer, item)

    def work(url):
        try:
            _decode(url, stop, publish)
        except Exception:
            pass  # FFmpeg messages include the address and access code. Never pass them on.
        publish(None)

    bridge = await asyncio.start_server(accept, "127.0.0.1", 0)
    port = bridge.sockets[0].getsockname()[1]
    worker = threading.Thread(
        target=work, args=(f"rtsp://{user}:{code}@127.0.0.1:{port}{path}",), daemon=True
    )
    worker.start()
    try:
        while True:
            async with asyncio.timeout(15):
                frame = await latest.get()
            if frame is None:
                raise OSError("Video ended")
            yield frame
    finally:
        stop.set()
        bridge.close()
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
