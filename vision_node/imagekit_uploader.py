"""Uploader asinkron + event gate + pembersihan retensi otomatis untuk ImageKit."""

from __future__ import annotations

import base64
import json
import logging
import math
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import cv2
import numpy as np

from confirmation import RecognitionResult

logger = logging.getLogger("vision_node.imagekit")

DEFAULT_IMAGEKIT_UPLOAD_URL = "https://upload.imagekit.io/api/v1/files/upload"
DEFAULT_IMAGEKIT_API_URL = "https://api.imagekit.io/v1"


@dataclass(frozen=True)
class UploadJob:
    """Satu tugas unggah gambar event beranotasi."""

    frame: np.ndarray
    event_type: str  # "valid", "unknown", atau "alert"
    event_label: str  # mis. "andi", "unknown", "FORCED_ENTRY"
    source_id: str
    tags: Tuple[str, ...]
    timestamp: datetime


@dataclass(frozen=True)
class UploadResult:
    """Ringkasan hasil unggah ke ImageKit."""

    ok: bool
    file_name: str
    url: Optional[str] = None
    file_id: Optional[str] = None
    error: Optional[str] = None


@dataclass
class _PresenceState:
    last_seen_sec: float
    last_upload_sec: float
    last_upload_bbox: Tuple[int, int, int, int]


class UploadEventGate:
    """Menyaring upload wajah agar hanya terjadi saat event penting:
    1. `first_seen`: orang terdeteksi pertama kali (atau kembali setelah absen >= `presence_timeout_sec`).
    2. `movement`: pergerakan signifikan dibanding posisi upload terakhir, setelah jeda
       minimal `min_upload_interval_sec`.
    """

    def __init__(
        self,
        min_upload_interval_sec: float = 15.0,
        presence_timeout_sec: float = 30.0,
        movement_threshold: float = 0.15,
        area_change_threshold: float = 0.35,
    ) -> None:
        self.min_upload_interval_sec = max(0.0, float(min_upload_interval_sec))
        self.presence_timeout_sec = max(1.0, float(presence_timeout_sec))
        self.movement_threshold = max(0.01, float(movement_threshold))
        self.area_change_threshold = max(0.05, float(area_change_threshold))
        self._states: Dict[str, _PresenceState] = {}

    def observe_frame(
        self,
        results: Sequence[RecognitionResult],
        now_sec: Optional[float] = None,
    ) -> None:
        """Perbarui timestamp kehadiran tiap label yang sedang terlihat di frame."""
        now = time.monotonic() if now_sec is None else now_sec
        for res in results:
            state = self._states.get(res.user)
            if state is not None and (now - state.last_seen_sec) < self.presence_timeout_sec:
                state.last_seen_sec = now

    def reset(self) -> None:
        self._states.clear()

    def _is_significant_movement(
        self,
        prev_bbox: Tuple[int, int, int, int],
        curr_bbox: Tuple[int, int, int, int],
        frame_shape: Tuple[int, ...],
    ) -> bool:
        frame_h, frame_w = int(frame_shape[0]), int(frame_shape[1])
        diag = math.hypot(frame_w, frame_h)
        if diag <= 0:
            return False

        px, py, pw, ph = prev_bbox
        cx, cy, cw, ch = curr_bbox
        prev_center = (px + pw / 2.0, py + ph / 2.0)
        curr_center = (cx + cw / 2.0, cy + ch / 2.0)
        dist_ratio = math.hypot(
            curr_center[0] - prev_center[0],
            curr_center[1] - prev_center[1],
        ) / diag
        if dist_ratio >= self.movement_threshold:
            return True

        prev_area = max(1, pw * ph)
        curr_area = max(1, cw * ch)
        area_ratio = abs(curr_area - prev_area) / prev_area
        return area_ratio >= self.area_change_threshold

    def should_trigger(
        self,
        label: str,
        bbox: Tuple[int, int, int, int],
        frame_shape: Tuple[int, ...],
        now_sec: Optional[float] = None,
    ) -> Optional[str]:
        """Kembalikan alasan upload (`'first_seen'` / `'movement'`), atau `None` jika dilewati."""
        now = time.monotonic() if now_sec is None else now_sec
        state = self._states.get(label)

        if state is None or (now - state.last_seen_sec) >= self.presence_timeout_sec:
            self._states[label] = _PresenceState(
                last_seen_sec=now,
                last_upload_sec=now,
                last_upload_bbox=bbox,
            )
            return "first_seen"

        state.last_seen_sec = now
        if (now - state.last_upload_sec) < self.min_upload_interval_sec:
            return None

        if self._is_significant_movement(state.last_upload_bbox, bbox, frame_shape):
            state.last_upload_sec = now
            state.last_upload_bbox = bbox
            return "movement"

        return None


def parse_upload_triggers(raw: str) -> Set[str]:
    """Parse daftar pemicu upload (`all`, atau subset dari `valid,unknown,alert`)."""
    tokens = {t.strip().lower() for t in raw.split(",") if t.strip()}
    if not tokens or "all" in tokens:
        return {"valid", "unknown", "alert"}
    if "none" in tokens:
        return set()
    return tokens & {"valid", "unknown", "alert"}


def parse_iso_utc(raw: str) -> Optional[datetime]:
    """Parse timestamp ISO-8601 UTC dari ImageKit (`2026-12-01T10:00:00.000Z`)."""
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sanitize_token(value: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in value.strip())
    return cleaned.strip("_") or "event"


def _encode_multipart_form(
    fields: Sequence[Tuple[str, str]],
    boundary: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Bangun body `multipart/form-data` murni dengan stdlib Python."""
    b = boundary or f"----VisionNodeImageKit{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            f"--{b}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    parts.append(f"--{b}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={b}"


class ImageKitUploader:
    """Worker asinkron non-blocking untuk upload event & pembersihan berkala di ImageKit."""

    def __init__(
        self,
        private_key: str,
        upload_url: str = DEFAULT_IMAGEKIT_UPLOAD_URL,
        api_url: str = DEFAULT_IMAGEKIT_API_URL,
        folder: str = "/smart-access/events",
        upload_on: str = "all",
        jpeg_quality: int = 85,
        timeout_sec: float = 10.0,
        retention_hours: float = 24.0,
        cleanup_interval_min: float = 60.0,
        max_queue_size: int = 32,
        on_result: Optional[Callable[[UploadResult], None]] = None,
    ) -> None:
        self.private_key = private_key.strip()
        self.upload_url = upload_url.strip() or DEFAULT_IMAGEKIT_UPLOAD_URL
        self.api_url = (api_url.strip() or DEFAULT_IMAGEKIT_API_URL).rstrip("/")
        self.folder = folder.strip() or "/smart-access/events"
        self.triggers: Set[str] = parse_upload_triggers(upload_on)
        self.jpeg_quality = max(30, min(100, int(jpeg_quality)))
        self.timeout_sec = float(timeout_sec)
        self.retention_hours = float(retention_hours)
        self.cleanup_interval_sec = max(60.0, float(cleanup_interval_min) * 60.0)
        self.on_result = on_result

        self._queue: queue.Queue[Optional[UploadJob]] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_cleanup_monotonic: float = 0.0

    @property
    def is_configured(self) -> bool:
        return bool(self.private_key) and bool(self.triggers)

    @property
    def _auth_header(self) -> str:
        auth_raw = f"{self.private_key}:".encode("utf-8")
        return "Basic " + base64.b64encode(auth_raw).decode("ascii")

    def should_upload(self, event_type: str) -> bool:
        return self.is_configured and event_type.lower() in self.triggers

    def start(self) -> None:
        if not self.is_configured:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._last_cleanup_monotonic = 0.0
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="imagekit-uploader",
            daemon=True,
        )
        self._thread.start()
        ret_str = f"{self.retention_hours:g}h" if self.retention_hours > 0 else "off"
        logger.info(
            "[IMAGEKIT] Uploader aktif | folder=%s | triggers=%s | retention=%s",
            self.folder,
            ",".join(sorted(self.triggers)),
            ret_str,
        )

    def stop(self, drain_timeout_sec: float = 3.0) -> None:
        self._stop_event.set()
        if self._thread is None:
            return
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=drain_timeout_sec)
        self._thread = None

    def enqueue(
        self,
        frame: np.ndarray,
        event_type: str,
        event_label: str,
        source_id: str,
        tags: Sequence[str] = (),
    ) -> bool:
        """Antrekan frame beranotasi untuk diunggah secara asinkron tanpa memblokir kamera."""
        if not self.should_upload(event_type):
            return False

        job = UploadJob(
            frame=frame.copy(),
            event_type=event_type.lower(),
            event_label=event_label,
            source_id=source_id,
            tags=tuple(tags),
            timestamp=datetime.now(),
        )
        try:
            self._queue.put_nowait(job)
            return True
        except queue.Full:
            logger.warning(
                "[IMAGEKIT] Antrean upload penuh, melewati event %s (%s)",
                event_type,
                event_label,
            )
            return False

    def cleanup_old_files(self, now_utc: Optional[datetime] = None) -> int:
        """Hapus file gambar pada `self.folder` yang lebih tua dari `retention_hours`."""
        if not self.private_key or self.retention_hours <= 0:
            return 0

        now = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
        cutoff = now - timedelta(hours=self.retention_hours)

        params = urllib.parse.urlencode(
            {
                "path": self.folder,
                "fileType": "image",
                "limit": "100",
                "sort": "ASC_CREATED",
            }
        )
        list_url = f"{self.api_url}/files?{params}"
        list_req = urllib.request.Request(
            list_url,
            headers={
                "Authorization": self._auth_header,
                "User-Agent": "VisionNode/1.0",
            },
            method="GET",
        )

        try:
            with urllib.request.urlopen(list_req, timeout=self.timeout_sec) as resp:
                items = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            logger.warning("[IMAGEKIT] Gagal mengambil daftar file untuk cleanup: %s", exc)
            return 0

        if not isinstance(items, list):
            return 0

        expired_ids: List[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            file_id = item.get("fileId")
            created_raw = item.get("createdAt")
            if not file_id or not created_raw:
                continue
            created_dt = parse_iso_utc(str(created_raw))
            if created_dt is not None and created_dt < cutoff:
                expired_ids.append(str(file_id))

        if not expired_ids:
            return 0

        deleted_total = 0
        delete_url = f"{self.api_url}/files/batch/deleteByFileIds"
        for start_idx in range(0, len(expired_ids), 100):
            batch = expired_ids[start_idx : start_idx + 100]
            payload = json.dumps({"fileIds": batch}).encode("utf-8")
            del_req = urllib.request.Request(
                delete_url,
                data=payload,
                headers={
                    "Authorization": self._auth_header,
                    "Content-Type": "application/json",
                    "User-Agent": "VisionNode/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(del_req, timeout=self.timeout_sec):
                    deleted_total += len(batch)
            except Exception as exc:
                logger.warning("[IMAGEKIT] Gagal menghapus %d file lama: %s", len(batch), exc)

        if deleted_total > 0:
            logger.info(
                "[IMAGEKIT] Cleanup selesai: %d gambar lebih tua dari %g jam dihapus dari %s",
                deleted_total,
                self.retention_hours,
                self.folder,
            )
        return deleted_total

    def upload_job(self, job: UploadJob) -> UploadResult:
        """Encode frame ke JPEG dan kirim ke ImageKit Upload API (HTTP Basic Auth)."""
        ts = job.timestamp.strftime("%Y%m%d_%H%M%S_%f")[:-3]
        src_tok = _sanitize_token(job.source_id)
        lbl_tok = _sanitize_token(job.event_label)
        file_name = f"{ts}_{src_tok}_{lbl_tok}.jpg"

        ok, encoded = cv2.imencode(
            ".jpg",
            job.frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality],
        )
        if not ok:
            return UploadResult(ok=False, file_name=file_name, error="JPEG encode failed")

        b64_data = base64.b64encode(encoded.tobytes()).decode("ascii")
        data_uri = f"data:image/jpeg;base64,{b64_data}"

        all_tags = ["vision_node", src_tok, _sanitize_token(job.event_type), lbl_tok]
        for extra in job.tags:
            tok = _sanitize_token(extra)
            if tok and tok not in all_tags:
                all_tags.append(tok)

        fields = [
            ("file", data_uri),
            ("fileName", file_name),
            ("folder", self.folder),
            ("tags", ",".join(all_tags)),
            ("useUniqueFileName", "true"),
        ]
        body, content_type = _encode_multipart_form(fields)

        req = urllib.request.Request(
            self.upload_url,
            data=body,
            headers={
                "Authorization": self._auth_header,
                "Content-Type": content_type,
                "User-Agent": "VisionNode/1.0",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
            data = json.loads(resp_body) if resp_body else {}
            result = UploadResult(
                ok=True,
                file_name=file_name,
                url=data.get("url"),
                file_id=data.get("fileId"),
            )
            logger.info("[IMAGEKIT] Terunggah: %s -> %s", file_name, result.url or "OK")
            return result
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:200]
            msg = f"HTTP {exc.code}: {err_body}"
            logger.error("[IMAGEKIT] Gagal unggah %s (%s)", file_name, msg)
            return UploadResult(ok=False, file_name=file_name, error=msg)
        except Exception as exc:
            msg = str(exc)
            logger.error("[IMAGEKIT] Gagal unggah %s (%s)", file_name, msg)
            return UploadResult(ok=False, file_name=file_name, error=msg)

    def _maybe_run_cleanup(self) -> None:
        if self.retention_hours <= 0:
            return
        now_m = time.monotonic()
        if (
            self._last_cleanup_monotonic == 0.0
            or (now_m - self._last_cleanup_monotonic) >= self.cleanup_interval_sec
        ):
            self._last_cleanup_monotonic = now_m
            self.cleanup_old_files()

    def _worker_loop(self) -> None:
        while True:
            if not self._stop_event.is_set():
                self._maybe_run_cleanup()

            try:
                job = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self._stop_event.is_set():
                    break
                continue

            if job is None:
                self._queue.task_done()
                break

            result = self.upload_job(job)
            if self.on_result is not None:
                try:
                    self.on_result(result)
                except Exception as exc:
                    logger.debug("[IMAGEKIT] Callback error: %s", exc)
            self._queue.task_done()
            time.sleep(0.01)
