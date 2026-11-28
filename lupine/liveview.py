"""LiveView frame wrapper, iterator stream, and built-in MJPEG HTTP preview server."""

from __future__ import annotations

import io
import json
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterator

from PIL import Image

from .exceptions import PTPError
from .protocol.opcodes import PTP_RC_ACCESS_DENIED, PTP_RC_DEVICE_BUSY

_PREVIEW_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Lupine LiveView — Sony Alpha</title>
<style>
  body { margin: 0; background: #111317; color: #e5e7eb; font-family: system-ui, sans-serif;
         display: flex; flex-direction: column; align-items: center; padding: 20px; }
  header { display: flex; gap: 16px; align-items: center; margin-bottom: 14px; }
  h1 { font-size: 18px; margin: 0; font-weight: 600; }
  img { max-width: 95vw; max-height: 80vh; border-radius: 8px; border: 1px solid #2d333b; }
  a.btn { background: #2563eb; color: #fff; text-decoration: none; padding: 7px 14px;
          border-radius: 6px; font-size: 13px; }
  pre { background: #1a1d24; padding: 10px 14px; border-radius: 6px; font-size: 12px;
        max-width: 95vw; overflow-x: auto; }
</style>
</head>
<body>
  <header>
    <h1>Lupine LiveView</h1>
    <a class="btn" href="/snapshot.jpg" download="snapshot.jpg">Download Frame</a>
    <a class="btn" href="/status.json" target="_blank">Status JSON</a>
  </header>
  <img src="/stream.mjpg" alt="Camera LiveView Stream" />
  <pre id="status">Loading status...</pre>
  <script>
    async function refresh() {
      try {
        const r = await fetch('/status.json');
        document.getElementById('status').textContent = JSON.stringify(await r.json(), null, 2);
      } catch (e) {}
    }
    refresh();
    setInterval(refresh, 2000);
  </script>
</body>
</html>
"""


@dataclass
class LiveViewFrame:
    """Single LiveView JPEG frame returned by the camera."""

    jpeg: bytes
    timestamp: float
    header: bytes = b""
    width: int | None = None
    height: int | None = None

    def to_pil(self) -> Image.Image:
        """Decode the frame into a PIL Image."""
        return Image.open(io.BytesIO(self.jpeg))


class LiveViewStream:
    """Iterable LiveView stream and MJPEG HTTP server."""

    def __init__(self, camera, fps: float = 15.0) -> None:
        if fps <= 0:
            raise ValueError("fps must be positive")
        self.camera = camera
        self.fps = fps
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def __iter__(self) -> Iterator[LiveViewFrame]:
        self._stop.clear()
        period = 1.0 / self.fps
        while not self._stop.is_set():
            t0 = time.monotonic()
            yield self.camera.get_liveview_frame()
            elapsed = time.monotonic() - t0
            sleep_for = period - elapsed
            if sleep_for > 0:
                if self._stop.wait(sleep_for):
                    break

    def __enter__(self) -> "LiveViewStream":
        self._stop.clear()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    def create_mjpeg_server(
        self, host: str = "127.0.0.1", port: int = 8080
    ) -> ThreadingHTTPServer:
        """Build a ThreadingHTTPServer serving /, /stream.mjpg, /snapshot.jpg, and /status.json."""
        camera = self.camera
        fps = self.fps
        stream_ref = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/" or self.path == "/index.html":
                    body = _PREVIEW_HTML.encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/snapshot.jpg":
                    frame = camera.get_liveview_frame()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(frame.jpeg)))
                    self.end_headers()
                    self.wfile.write(frame.jpeg)
                    return

                if self.path == "/status.json":
                    body = json.dumps(camera.get_status()).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/stream.mjpg":
                    self.send_response(HTTPStatus.OK)
                    self.send_header(
                        "Content-Type", "multipart/x-mixed-replace; boundary=frame"
                    )
                    self.end_headers()
                    period = 1.0 / fps
                    try:
                        while not stream_ref._stop.is_set():
                            t0 = time.monotonic()
                            try:
                                frame = camera.get_liveview_frame()
                            except PTPError as exc:
                                if exc.response_code in (PTP_RC_ACCESS_DENIED, PTP_RC_DEVICE_BUSY):
                                    if stream_ref._stop.wait(0.05):
                                        break
                                    continue
                                raise
                            header = (
                                b"--frame\r\n"
                                b"Content-Type: image/jpeg\r\n"
                                + f"Content-Length: {len(frame.jpeg)}\r\n\r\n".encode("ascii")
                            )
                            self.wfile.write(header + frame.jpeg + b"\r\n")
                            self.wfile.flush()
                            rem = period - (time.monotonic() - t0)
                            if rem > 0 and stream_ref._stop.wait(rem):
                                break
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    return

                self.send_error(HTTPStatus.NOT_FOUND)

        return ThreadingHTTPServer((host, port), _Handler)

    def serve_mjpeg(self, host: str = "127.0.0.1", port: int = 8080) -> None:
        """Serve the LiveView MJPEG stream until interrupted (Ctrl+C or .stop())."""
        server = self.create_mjpeg_server(host=host, port=port)
        try:
            server.serve_forever()
        finally:
            self.stop()
            server.server_close()
