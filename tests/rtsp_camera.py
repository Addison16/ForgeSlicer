"""Small RTSPS server with real H.264 video, standing in for an X1, P2 or H2 camera."""

import asyncio
import functools
import hashlib
import re
import threading
from fractions import Fraction

USER, REALM, NONCE = "bblp", "camera", "5f1a"


@functools.cache
def packets(count=60):
    """Encode a clip once and return its RTP packets and session description."""
    import socket

    import av
    from PIL import Image

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sink:
        sink.bind(("127.0.0.1", 0))
        sink.settimeout(0.2)
        rows, done = [], threading.Event()

        def collect():
            while True:
                try:
                    rows.append(sink.recv(65536))
                except TimeoutError:
                    if done.is_set():
                        return

        thread = threading.Thread(target=collect)
        thread.start()
        try:
            with av.open(
                f"rtp://127.0.0.1:{sink.getsockname()[1]}?pkt_size=1200", "w", format="rtp"
            ) as out:
                stream = out.add_stream("libx264", rate=30, options={"tune": "zerolatency", "g": "10"})
                codec = stream.codec_context
                codec.width, codec.height, codec.pix_fmt = 1920, 1080, "yuv420p"
                for n in range(count):
                    frame = av.VideoFrame.from_image(Image.new("RGB", (1920, 1080), (230, 100, n)))
                    frame.pts, frame.time_base = n, Fraction(1, 30)
                    for packet in stream.encode(frame):
                        out.mux(packet)
                for packet in stream.encode(None):
                    out.mux(packet)
        finally:
            done.set()
            thread.join()
    kind = rows[0][1] & 127
    return rows, (
        f"v=0\r\no=- 0 0 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\nm=video 0 RTP/AVP {kind}\r\n"
        f"a=rtpmap:{kind} H264/90000\r\na=fmtp:{kind} packetization-mode=1\r\n"
        "a=control:track1\r\n"
    )


class Camera:
    def __init__(self, code):
        self.rows, self.sdp = packets()
        self.code, self.requests, self.open = code, [], 0

    def allowed(self, method, head):
        fields = dict(re.findall(r'(\w+)="([^"]*)"', head))

        def digest(text):
            return hashlib.md5(text.encode()).hexdigest()

        first = digest(f"{USER}:{REALM}:{self.code}")
        second = digest(f"{method}:{fields.get('uri')}")
        return fields.get("response") == digest(f"{first}:{NONCE}:{second}")

    async def __call__(self, reader, writer):
        self.open += 1
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                method, url = head.split()[:2]
                self.requests.append((method, url, "Authorization" in head))
                number = re.search(r"CSeq: (\d+)", head)[1]
                lines, body = ["CSeq: " + number], ""
                status = "200 OK"
                if method == "OPTIONS":
                    lines.append("Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN")
                elif not self.allowed(method, head):
                    status = "401 Unauthorized"
                    lines.append(f'WWW-Authenticate: Digest realm="{REALM}", nonce="{NONCE}"')
                elif method == "DESCRIBE":
                    # Like a printer, answer with its own address and not the bridge's.
                    lines += ["Content-Base: rtsps://192.168.1.60:322/streaming/live/1/"]
                    lines += ["Content-Type: application/sdp"]
                    body = self.sdp
                elif method == "SETUP":
                    lines += ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1", "Session: 1"]
                else:
                    lines.append("Session: 1")
                lines.append(f"Content-Length: {len(body)}")
                writer.write(f"RTSP/1.0 {status}\r\n{'\r\n'.join(lines)}\r\n\r\n{body}".encode())
                if method == "PLAY" and status.startswith("200"):
                    for row in self.rows:
                        writer.write(b"$\0" + len(row).to_bytes(2) + row)
                        await writer.drain()
                        await asyncio.sleep(0.002)
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            self.open -= 1
            writer.close()
