"""Abstraksi sumber gambar (ImageSource) untuk Vision Node.

Mendukung berbagai sumber frame BGR (OpenCV) tanpa mengubah pipeline pengenalan wajah:
- Webcam lokal (`0`, `webcam:0`)
- ESP32-CAM MJPEG HTTP stream (`http://<ip>:81/stream`, `mjpeg:http://...`)
- ESP32-CAM HTTP JPEG snapshot (`snapshot:http://<ip>/capture`, atau URL `/capture`, `/jpg`)
- HTTP Push server di Laptop (`http-push://0.0.0.0:8080/frame`, `push:8080`)
- File gambar / folder dataset uji / file video (`file:<path>` atau path lokal)
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union
from urllib.parse import urlparse

import cv2
import numpy as np

logger = logging.getLogger("vision_node.image_source")

IMAGE_FILE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
VIDEO_FILE_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov"}
SNAPSHOT_PATH_SUFFIXES = ("/capture", "/jpg", "/jpeg", "/snapshot", "/cam-hi.jpg", "/cam-lo.jpg")


class ImageSource(ABC):
    """Antarmuka abstrak penghasil frame BGR (`np.ndarray`) untuk Vision Node."""

    @property
    @abstractmethod
    def label(self) -> str:
        """Label singkat sumber gambar untuk log dan overlay UI."""

    @abstractmethod
    def open(self) -> bool:
        """Buka / inisialisasi sumber gambar. Mengembalikan True jika berhasil."""

    @abstractmethod
    def read(self) -> Optional[np.ndarray]:
        """Ambil frame BGR terbaru, atau None jika frame belum tersedia / gagal dibaca."""

    @abstractmethod
    def close(self) -> None:
        """Tutup dan bebaskan resource sumber gambar."""

    def __enter__(self) -> "ImageSource":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class WebcamSource(ImageSource):
    """Sumber gambar dari Webcam Laptop / USB lokal via OpenCV."""

    def __init__(self, index: int = 0, width: int = 640, height: int = 480) -> None:
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self._cap: Optional[cv2.VideoCapture] = None

    @property
    def label(self) -> str:
        return f"WEBCAM:{self.index}"

    def open(self) -> bool:
        self.close()
        if sys.platform == "win32":
            cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(self.index)
        else:
            cap = cv2.VideoCapture(self.index)

        if not cap.isOpened():
            cap.release()
            return False

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self._cap = cap
        return True

    def read(self) -> Optional[np.ndarray]:
        if self._cap is None or not self._cap.isOpened():
            return None
        ok, frame = self._cap.read()
        return frame if ok and frame is not None else None

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class MjpegStreamSource(ImageSource):
    """Sumber gambar dari stream HTTP MJPEG (mis. ESP32-CAM `http://<ip>:81/stream`).

    Membaca stream pada thread terpisah dan selalu menyimpan frame JPEG terbaru agar
    tidak terjadi antrean frame lama (latensi rendah).
    """

    def __init__(self, url: str, timeout_sec: float = 5.0) -> None:
        self.url = url
        self.timeout_sec = float(timeout_sec)

        self._lock = threading.Lock()
        self._frame_ready = threading.Condition(self._lock)
        self._latest_frame: Optional[np.ndarray] = None
        self._frame_seq: int = 0
        self._last_read_seq: int = 0
        self._stop_event = threading.Event()
        self._stream_error = False
        self._thread: Optional[threading.Thread] = None
        self._response = None

    @property
    def label(self) -> str:
        return f"MJPEG:{self.url}"

    def open(self) -> bool:
        self.close()
        self._stop_event.clear()
        self._stream_error = False
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": "VisionNode/1.0"})
            self._response = urllib.request.urlopen(req, timeout=self.timeout_sec)
        except Exception as exc:
            logger.warning("Gagal membuka MJPEG stream '%s': %s", self.url, exc)
            self._response = None
            return False

        self._thread = threading.Thread(
            target=self._reader_loop,
            name="mjpeg-reader",
            daemon=True,
        )
        self._thread.start()
        return True

    def _reader_loop(self) -> None:
        buf = bytearray()
        try:
            while not self._stop_event.is_set() and self._response is not None:
                chunk = self._response.read(4096)
                if not chunk:
                    break
                buf.extend(chunk)

                # Ekstrak frame JPEG utuh (SOI 0xFFD8 .. EOI 0xFFD9)
                while True:
                    start = buf.find(b"\xff\xd8")
                    if start == -1:
                        # Simpan 1 byte terakhir untuk jaga-jaga boundary terbelah
                        if len(buf) > 1:
                            del buf[:-1]
                        break

                    end = buf.find(b"\xff\xd9", start + 2)
                    if end == -1:
                        if start > 0:
                            del buf[:start]
                        break

                    jpg_bytes = bytes(buf[start : end + 2])
                    del buf[: end + 2]

                    arr = np.frombuffer(jpg_bytes, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        with self._frame_ready:
                            self._latest_frame = frame
                            self._frame_seq += 1
                            self._frame_ready.notify_all()
        except Exception as exc:
            if not self._stop_event.is_set():
                logger.warning("MJPEG stream terputus (%s): %s", self.url, exc)
        finally:
            with self._frame_ready:
                self._stream_error = True
                self._frame_ready.notify_all()

    def read(self) -> Optional[np.ndarray]:
        with self._frame_ready:
            if self._frame_seq == self._last_read_seq and not self._stream_error:
                self._frame_ready.wait(timeout=min(self.timeout_sec, 1.0))

            if self._frame_seq != self._last_read_seq and self._latest_frame is not None:
                self._last_read_seq = self._frame_seq
                return self._latest_frame.copy()

            return None

    def close(self) -> None:
        self._stop_event.set()
        if self._response is not None:
            try:
                self._response.close()
            except Exception:
                pass
            self._response = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None


class HttpSnapshotSource(ImageSource):
    """Sumber gambar dengan polling HTTP JPEG snapshot (mis. ESP32-CAM `/capture`)."""

    def __init__(
        self,
        url: str,
        timeout_sec: float = 5.0,
        poll_interval_ms: int = 100,
    ) -> None:
        self.url = url
        self.timeout_sec = float(timeout_sec)
        self.poll_interval_sec = max(0.0, poll_interval_ms / 1000.0)
        self._opened = False
        self._last_fetch_time = 0.0

    @property
    def label(self) -> str:
        return f"SNAPSHOT:{self.url}"

    def _fetch_frame(self) -> Optional[np.ndarray]:
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": "VisionNode/1.0"})
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read()
            if not raw:
                return None
            arr = np.frombuffer(raw, dtype=np.uint8)
            return cv2.imdecode(arr, cv2.IMREAD_COLOR)
        except Exception as exc:
            logger.debug("Gagal mengambil snapshot dari '%s': %s", self.url, exc)
            return None

    def open(self) -> bool:
        frame = self._fetch_frame()
        if frame is None:
            logger.warning("Snapshot endpoint '%s' tidak merespons gambar JPEG valid.", self.url)
            self._opened = False
            return False
        self._opened = True
        self._last_fetch_time = time.monotonic()
        return True

    def read(self) -> Optional[np.ndarray]:
        if not self._opened:
            return None
        elapsed = time.monotonic() - self._last_fetch_time
        if elapsed < self.poll_interval_sec:
            time.sleep(self.poll_interval_sec - elapsed)
        self._last_fetch_time = time.monotonic()
        return self._fetch_frame()

    def close(self) -> None:
        self._opened = False


class HttpPushSource(ImageSource):
    """Server HTTP ringan di Laptop yang menerima upload JPEG via `POST /frame`.

    Cocok untuk ESP32-CAM mode event-driven / hemat daya yang mengirim foto ke Laptop
    saat mendeteksi gerakan atau secara berkala.
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8080,
        path: str = "/frame",
        wait_timeout_sec: float = 0.25,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.path = path if path.startswith("/") else f"/{path}"
        self.wait_timeout_sec = float(wait_timeout_sec)

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._latest_frame: Optional[np.ndarray] = None
        self._frame_seq = 0
        self._last_read_seq = 0
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def label(self) -> str:
        return f"HTTP_PUSH:{self.host}:{self.port}{self.path}"

    @property
    def bound_port(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        return self.port

    def open(self) -> bool:
        self.close()
        parent = self

        class FrameUploadHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health":
                    body = b'{"status":"ok"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404, "Not Found")

            def do_POST(self) -> None:  # noqa: N802
                if self.path != parent.path:
                    self.send_error(404, f"Expected POST {parent.path}")
                    return

                content_length = int(self.headers.get("Content-Length", "0"))
                if content_length <= 0 or content_length > 10 * 1024 * 1024:
                    self.send_error(400, "Invalid Content-Length")
                    return

                raw = self.rfile.read(content_length)
                arr = np.frombuffer(raw, dtype=np.uint8)
                frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if frame is None:
                    self.send_error(400, "Invalid image payload")
                    return

                with parent._cond:
                    parent._latest_frame = frame
                    parent._frame_seq += 1
                    parent._cond.notify_all()

                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:
                logger.debug("HttpPushSource: " + format, *args)

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), FrameUploadHandler)
        except OSError as exc:
            logger.error("Gagal menjalankan HTTP Push server di %s:%d: %s", self.host, self.port, exc)
            self._server = None
            return False

        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="http-push-server",
            daemon=True,
        )
        self._thread.start()
        logger.info("HTTP Push server aktif di http://%s:%d%s", self.host, self.bound_port, self.path)
        return True

    def read(self) -> Optional[np.ndarray]:
        with self._cond:
            if self._frame_seq == self._last_read_seq:
                self._cond.wait(timeout=self.wait_timeout_sec)
            if self._frame_seq != self._last_read_seq and self._latest_frame is not None:
                self._last_read_seq = self._frame_seq
                return self._latest_frame.copy()
            return None

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None


class FileImageSource(ImageSource):
    """Sumber gambar dari 1 file gambar, folder berisi gambar, atau file video lokal."""

    def __init__(self, path: Union[str, Path], loop: bool = True) -> None:
        self.path = Path(path)
        self.loop = loop
        self._image_paths: List[Path] = []
        self._image_idx = 0
        self._cap: Optional[cv2.VideoCapture] = None

    @property
    def label(self) -> str:
        return f"FILE:{self.path.name}"

    def open(self) -> bool:
        self.close()
        if not self.path.exists():
            logger.error("Path sumber file tidak ditemukan: %s", self.path)
            return False

        if self.path.is_dir():
            self._image_paths = sorted(
                p
                for p in self.path.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_FILE_EXTENSIONS
            )
            self._image_idx = 0
            return len(self._image_paths) > 0

        ext = self.path.suffix.lower()
        if ext in IMAGE_FILE_EXTENSIONS:
            self._image_paths = [self.path]
            self._image_idx = 0
            return True

        if ext in VIDEO_FILE_EXTENSIONS:
            cap = cv2.VideoCapture(str(self.path))
            if not cap.isOpened():
                cap.release()
                return False
            self._cap = cap
            return True

        logger.error("Format file sumber tidak didukung: %s", self.path)
        return False

    def read(self) -> Optional[np.ndarray]:
        if self._cap is not None:
            ok, frame = self._cap.read()
            if not ok and self.loop:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self._cap.read()
            return frame if ok and frame is not None else None

        if not self._image_paths:
            return None

        if self._image_idx >= len(self._image_paths):
            if not self.loop:
                return None
            self._image_idx = 0

        img = cv2.imread(str(self._image_paths[self._image_idx]))
        self._image_idx += 1
        return img

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        self._image_paths.clear()
        self._image_idx = 0


class FallbackImageSource(ImageSource):
    """Wrapper auto-reconnect & fallback otomatis dari sumber utama ke cadangan (mis. Webcam 0)."""

    def __init__(
        self,
        primary: ImageSource,
        fallback: Optional[ImageSource] = None,
        max_consecutive_failures: int = 15,
        reconnect_delay_sec: float = 2.0,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self.reconnect_delay_sec = float(reconnect_delay_sec)

        self._active: ImageSource = primary
        self._failures = 0

    @property
    def label(self) -> str:
        return self._active.label

    def open(self) -> bool:
        self._failures = 0
        if self.primary.open():
            self._active = self.primary
            return True

        if self.fallback is not None:
            logger.warning(
                "Gagal membuka '%s'. Fallback otomatis ke '%s'...",
                self.primary.label,
                self.fallback.label,
            )
            if self.fallback.open():
                self._active = self.fallback
                return True
        return False

    def read(self) -> Optional[np.ndarray]:
        frame = self._active.read()
        if frame is not None:
            self._failures = 0
            return frame

        # HttpPushSource wajar mengembalikan None saat menunggu POST berikutnya
        if isinstance(self._active, HttpPushSource):
            return None

        self._failures += 1
        if self._failures < self.max_consecutive_failures:
            return None

        logger.warning(
            "Sumber '%s' gagal terbaca %dx. Mencoba reconnect dalam %.1f detik...",
            self._active.label,
            self._failures,
            self.reconnect_delay_sec,
        )
        self._active.close()
        if self.reconnect_delay_sec > 0:
            time.sleep(self.reconnect_delay_sec)

        self._failures = 0
        if self._active.open():
            return self._active.read()

        if self._active is self.primary and self.fallback is not None:
            logger.warning(
                "Reconnect '%s' gagal. Beralih ke fallback '%s'.",
                self.primary.label,
                self.fallback.label,
            )
            if self.fallback.open():
                self._active = self.fallback
                return self._active.read()

        return None

    def close(self) -> None:
        self.primary.close()
        if self.fallback is not None:
            self.fallback.close()


def create_image_source(
    spec: Union[int, str, Path],
    *,
    width: int = 640,
    height: int = 480,
    timeout_sec: float = 5.0,
    poll_interval_ms: int = 100,
    loop_files: bool = True,
) -> ImageSource:
    """Factory untuk membuat `ImageSource` dari string/int konfigurasi.

    Format yang didukung:
    - `0` / `"0"` / `"webcam:0"`                          -> WebcamSource(0)
    - `"http://<ip>:81/stream"` / `"mjpeg:http://..."`    -> MjpegStreamSource
    - `"snapshot:http://<ip>/capture"` / URL `/capture`   -> HttpSnapshotSource
    - `"http-push://0.0.0.0:8080/frame"` / `"push:8080"`  -> HttpPushSource
    - `"file:<path>"` / path file atau folder lokal       -> FileImageSource
    """
    if isinstance(spec, int):
        return WebcamSource(index=spec, width=width, height=height)

    if isinstance(spec, Path):
        return FileImageSource(path=spec, loop=loop_files)

    raw = str(spec).strip()
    lower = raw.lower()

    if raw.isdigit():
        return WebcamSource(index=int(raw), width=width, height=height)

    if lower.startswith("webcam:"):
        idx_str = raw.split(":", 1)[1].strip()
        if not idx_str.isdigit():
            raise ValueError(f"Index webcam tidak valid: '{raw}'")
        return WebcamSource(index=int(idx_str), width=width, height=height)

    if lower.startswith("mjpeg:"):
        url = raw.split(":", 1)[1].strip()
        return MjpegStreamSource(url=url, timeout_sec=timeout_sec)

    if lower.startswith("snapshot:"):
        url = raw.split(":", 1)[1].strip()
        return HttpSnapshotSource(
            url=url, timeout_sec=timeout_sec, poll_interval_ms=poll_interval_ms
        )

    if lower.startswith("push:"):
        port_str = raw.split(":", 1)[1].strip()
        if not port_str.isdigit():
            raise ValueError(f"Port http-push tidak valid: '{raw}'")
        return HttpPushSource(host="0.0.0.0", port=int(port_str), path="/frame")

    if lower.startswith("http-push://"):
        parsed = urlparse(raw)
        host = parsed.hostname or "0.0.0.0"
        port = parsed.port or 8080
        path = parsed.path or "/frame"
        return HttpPushSource(host=host, port=port, path=path)

    if lower.startswith("file:"):
        file_path = raw.split(":", 1)[1].strip()
        return FileImageSource(path=Path(file_path), loop=loop_files)

    if lower.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        url_path = (parsed.path or "").lower()
        if any(url_path.endswith(suffix) for suffix in SNAPSHOT_PATH_SUFFIXES):
            return HttpSnapshotSource(
                url=raw, timeout_sec=timeout_sec, poll_interval_ms=poll_interval_ms
            )
        return MjpegStreamSource(url=raw, timeout_sec=timeout_sec)

    return FileImageSource(path=Path(raw), loop=loop_files)


SOURCE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")


def parse_source_specs(raw_specs: Sequence[Union[int, str]]) -> List[Tuple[str, str]]:
    """Parse satu atau beberapa spesifikasi sumber gambar menjadi daftar `(source_id, spec)`.

    Mendukung:
    - Daftar argumen berulang (`--source ... --source ...`) maupun dipisah koma (`a=0,b=http://...`).
    - Nama eksplisit opsional dengan format `<source_id>=<spec>` (mis. `front=http://192.168.43.120:81/stream`).
    - Penamaan otomatis (`cam_1`, `cam_2`, ...) bila nama tidak diberikan.
    """
    parsed: List[Tuple[str, str]] = []
    used_ids: set[str] = set()
    auto_idx = 1

    for item in raw_specs:
        for token in str(item).split(","):
            token = token.strip()
            if not token:
                continue

            source_id: Optional[str] = None
            spec = token
            if "=" in token:
                candidate_id, rest = token.split("=", 1)
                candidate_id = candidate_id.strip()
                rest = rest.strip()
                if candidate_id and rest and SOURCE_ID_PATTERN.match(candidate_id):
                    source_id = candidate_id
                    spec = rest

            if source_id is None:
                while f"cam_{auto_idx}" in used_ids:
                    auto_idx += 1
                source_id = f"cam_{auto_idx}"
                auto_idx += 1
            elif source_id in used_ids:
                suffix = 2
                while f"{source_id}_{suffix}" in used_ids:
                    suffix += 1
                source_id = f"{source_id}_{suffix}"

            used_ids.add(source_id)
            parsed.append((source_id, spec))

    return parsed
