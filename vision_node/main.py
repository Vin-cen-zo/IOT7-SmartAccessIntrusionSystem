"""Entry point Vision Node: Multi-ImageSource -> YuNet + SFace -> MQTT `security/vision/result`."""

from __future__ import annotations

import argparse
import logging
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

import config
from confirmation import ConfirmationTracker, RecognitionResult
from image_source import (
    FallbackImageSource,
    ImageSource,
    WebcamSource,
    create_image_source,
    parse_source_specs,
)
from imagekit_uploader import ImageKitUploader, UploadEventGate, UploadResult
from mqtt_client import VisionMqttClient
from recognizer import FaceRecognizer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("vision_node")


class SourcePipeline:
    """Pipeline independen per kamera: reader thread async + ConfirmationTracker sendiri."""

    def __init__(
        self,
        source_id: str,
        image_source: ImageSource,
        tracker: ConfirmationTracker,
        upload_gate: Optional[UploadEventGate] = None,
    ) -> None:
        self.source_id = source_id
        self.image_source = image_source
        self.tracker = tracker
        self.upload_gate = upload_gate or UploadEventGate(
            min_upload_interval_sec=config.IMAGEKIT_MIN_UPLOAD_INTERVAL_SEC,
            presence_timeout_sec=config.IMAGEKIT_PRESENCE_TIMEOUT_SEC,
            movement_threshold=config.IMAGEKIT_MOVEMENT_THRESHOLD,
        )

        self._lock = threading.Lock()
        self._latest_frame: Optional[np.ndarray] = None
        self._frame_seq: int = 0
        self._last_consumed_seq: int = 0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self.prev_time: float = time.monotonic()
        self.fps: float = 0.0
        self.last_results: List[RecognitionResult] = []
        self.last_raw_frame: Optional[np.ndarray] = None
        self.last_display: Optional[np.ndarray] = None
        self._snapshot_lock = threading.Lock()

    def record_snapshot(
        self, frame: np.ndarray, results: Sequence[RecognitionResult]
    ) -> None:
        with self._snapshot_lock:
            self.last_raw_frame = frame.copy()
            self.last_results = list(results)

    def get_snapshot(self) -> Tuple[Optional[np.ndarray], List[RecognitionResult]]:
        with self._snapshot_lock:
            if self.last_raw_frame is None:
                return None, []
            return self.last_raw_frame.copy(), list(self.last_results)

    def start(self) -> bool:
        if not self.image_source.open():
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._capture_loop,
            name=f"src-{self.source_id}",
            daemon=True,
        )
        self._thread.start()
        return True

    def _capture_loop(self) -> None:
        while not self._stop_event.is_set():
            frame = self.image_source.read()
            if frame is None:
                time.sleep(0.01)
                continue
            with self._lock:
                self._latest_frame = frame
                self._frame_seq += 1

    def take_latest_frame(self) -> Optional[np.ndarray]:
        """Ambil frame terbaru yang belum diproses secara non-blocking."""
        with self._lock:
            if self._frame_seq == self._last_consumed_seq or self._latest_frame is None:
                return None
            self._last_consumed_seq = self._frame_seq
            return self._latest_frame.copy()

    def stop(self) -> None:
        self._stop_event.set()
        self.image_source.close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None


def make_placeholder_tile(
    source_id: str,
    source_label: str,
    width: int = config.GRID_TILE_WIDTH,
    height: int = config.GRID_TILE_HEIGHT,
) -> np.ndarray:
    """Tile sementara saat kamera belum mengirim frame (mis. menunggu HTTP Push / reconnect)."""
    tile = np.full((height, width, 3), 30, dtype=np.uint8)
    cv2.putText(
        tile,
        f"[{source_id}] {source_label}",
        (16, 40),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (220, 220, 220),
        2,
    )
    cv2.putText(
        tile,
        "Waiting for frame...",
        (16, height // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (0, 200, 255),
        2,
    )
    return tile


def compose_grid(
    tiles: Sequence[np.ndarray],
    tile_width: int = config.GRID_TILE_WIDTH,
    tile_height: int = config.GRID_TILE_HEIGHT,
) -> np.ndarray:
    """Susun 1 atau beberapa frame kamera menjadi satu kanvas grid seragam."""
    if not tiles:
        return np.zeros((tile_height, tile_width, 3), dtype=np.uint8)
    if len(tiles) == 1:
        return tiles[0]

    cols = math.ceil(math.sqrt(len(tiles)))
    rows = math.ceil(len(tiles) / cols)
    canvas = np.zeros((rows * tile_height, cols * tile_width, 3), dtype=np.uint8)

    for idx, tile in enumerate(tiles):
        r = idx // cols
        c = idx % cols
        resized = cv2.resize(tile, (tile_width, tile_height), interpolation=cv2.INTER_AREA)
        y0 = r * tile_height
        x0 = c * tile_width
        canvas[y0 : y0 + tile_height, x0 : x0 + tile_width] = resized

    return canvas


def annotate_event_frame(
    frame: np.ndarray,
    results: Sequence[RecognitionResult],
    source_id: str,
    event_title: str,
    banner_color: Tuple[int, int, int] = (0, 140, 0),
) -> np.ndarray:
    """Buat salinan frame beranotasi (bbox, landmark, label, & banner event) untuk upload."""
    annotated = frame.copy()
    h, w = annotated.shape[:2]

    for result in results:
        x, y, bw, bh = result.bbox
        color = (0, 210, 0) if result.face_valid else (0, 0, 230)
        cv2.rectangle(annotated, (x, y), (x + bw, y + bh), color, 2)
        if result.landmarks:
            for lx, ly in result.landmarks:
                cv2.circle(annotated, (lx, ly), 2, (255, 220, 0), -1)
        label = f"{result.user} ({result.score:.2f})"
        text_y = max(56, y - 10)
        cv2.putText(
            annotated,
            label,
            (x, text_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            color,
            2,
        )

    # Top event banner + timestamp
    cv2.rectangle(annotated, (0, 0), (w, 38), banner_color, -1)
    ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cv2.putText(
        annotated,
        f"[{source_id}] {event_title} | {ts_str}",
        (10, 26),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (255, 255, 255),
        2,
    )
    return annotated


def draw_overlay(
    frame: np.ndarray,
    results: Sequence[RecognitionResult],
    tracker: ConfirmationTracker,
    mqtt_connected: bool,
    dry_run: bool,
    fps: float,
    source_id: str,
    source_label: str,
) -> None:
    """Gambar bounding box, skor cosine, progress konfirmasi 5 frame, dan status MQTT."""
    h, w = frame.shape[:2]

    # Header bar
    cv2.rectangle(frame, (0, 0), (w, 34), (25, 25, 25), -1)
    if dry_run:
        mqtt_text = "DRY-RUN"
        mqtt_color = (0, 215, 255)
    elif mqtt_connected:
        mqtt_text = "MQTT:OK"
        mqtt_color = (80, 220, 80)
    else:
        mqtt_text = "MQTT:OFF"
        mqtt_color = (80, 80, 240)

    cv2.putText(
        frame,
        f"[{source_id}] {mqtt_text}",
        (10, 23),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        mqtt_color,
        2,
    )
    cv2.putText(
        frame,
        f"{source_label} | Faces:{len(results)} | {fps:.1f}fps",
        (200, 23),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (220, 220, 220),
        1,
    )

    for result in results:
        x, y, bw, bh = result.bbox
        color = (0, 210, 0) if result.face_valid else (0, 0, 230)
        cv2.rectangle(frame, (x, y), (x + bw, y + bh), color, 2)

        if result.landmarks:
            for lx, ly in result.landmarks:
                cv2.circle(frame, (lx, ly), 2, (255, 220, 0), -1)

        streak = tracker.label_counts.get(result.user, 0)
        label = f"{result.user} ({result.score:.2f}) [{streak}/{tracker.confirm_frames}]"
        text_y = max(52, y - 10)
        cv2.putText(
            frame,
            label,
            (x, text_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            color,
            2,
        )

    # Footer bar: progress konfirmasi & cooldown
    cv2.rectangle(frame, (0, h - 30), (w, h), (25, 25, 25), -1)
    rem_ms = tracker.cooldown_remaining_ms()
    if rem_ms > 0:
        status_str = f"Cooldown ({tracker.current_label or '-'}): {rem_ms / 1000.0:.1f}s | [R] Reload | [Q] Quit"
    else:
        status_str = (
            f"Primary: {tracker.current_label or '-'} "
            f"({tracker.consecutive_count}/{tracker.confirm_frames}) | [R] Reload | [Q] Quit"
        )
    cv2.putText(
        frame,
        status_str,
        (10, h - 9),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (230, 230, 230),
        1,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Vision Node (Multi-ImageSource + YuNet + SFace) -> MQTT security/vision/result"
    )
    parser.add_argument(
        "--source",
        action="append",
        dest="sources",
        default=None,
        help=(
            "Sumber gambar (bisa diulang atau dipisah koma, mendukung nama `id=spec`): "
            "0 / webcam:0, front=http://<ip>:81/stream, side=http://<ip>/capture, "
            "http-push://0.0.0.0:8080/frame, atau file:<path>"
        ),
    )
    parser.add_argument(
        "--broker",
        type=str,
        default=config.MQTT_BROKER_IP,
        help="IP/host Mosquitto Broker",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=config.MQTT_BROKER_PORT,
        help="Port Mosquitto Broker (default: 1883)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=config.SFACE_COSINE_THRESHOLD,
        help="Ambang cosine similarity SFace (default: 0.363)",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=config.DATASET_DIR,
        help="Path folder dataset/<username>/*.jpg",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="Jalankan tanpa jendela preview OpenCV (headless)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Uji lokal tanpa mengirim ke MQTT broker (hanya cetak payload JSON)",
    )
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="Nonaktifkan fallback otomatis ke webcam 0 (pada mode 1 kamera)",
    )
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="Nonaktifkan upload gambar event ke ImageKit meskipun kunci API dikonfigurasi",
    )
    parser.add_argument(
        "--upload-on",
        type=str,
        default=config.IMAGEKIT_UPLOAD_ON,
        help="Pemicu upload ImageKit: all | none | kombinasi koma dari valid,unknown,alert",
    )
    return parser


def update_blynk_image_gallery(
    image_url: str,
    auth_token: str,
    api_base_url: str = config.BLYNK_API_BASE_URL,
    pin: str = config.BLYNK_IMAGE_PIN,
    timeout_sec: float = config.BLYNK_TIMEOUT_SEC,
) -> bool:
    """Kirim URL snapshot ImageKit terbaru ke widget Image Gallery Blynk via HTTPS REST API."""
    token = auth_token.strip()
    url = image_url.strip()
    if not token or not url:
        return False

    base_url = (api_base_url.strip() or "https://blynk.cloud/external/api").rstrip("/")
    pin_name = (pin.strip() or "v5").lower()

    prop_query = urllib.parse.urlencode({"token": token, "pin": pin_name, "urls": url})
    val_query = urllib.parse.urlencode({"token": token, pin_name: "1"})
    endpoints = (
        f"{base_url}/update/property?{prop_query}",
        f"{base_url}/update?{val_query}",
    )

    try:
        for endpoint in endpoints:
            req = urllib.request.Request(
                endpoint,
                headers={"User-Agent": "VisionNode/1.0"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                resp.read()
        logger.info("[BLYNK] Image Gallery %s diperbarui -> %s", pin_name.upper(), url)
        return True
    except Exception as exc:
        logger.warning("[BLYNK] Gagal memperbarui %s: %s", pin_name.upper(), exc)
        return False


def make_blynk_on_result_callback(
    auth_token: str,
    api_base_url: str = config.BLYNK_API_BASE_URL,
    pin: str = config.BLYNK_IMAGE_PIN,
    timeout_sec: float = config.BLYNK_TIMEOUT_SEC,
) -> Callable[[UploadResult], None]:
    """Bangun callback `on_result` ImageKitUploader untuk meneruskan URL valid ke Blynk."""

    def _on_result(result: UploadResult) -> None:
        if not result.ok or not result.url:
            return
        update_blynk_image_gallery(
            image_url=result.url,
            auth_token=auth_token,
            api_base_url=api_base_url,
            pin=pin,
            timeout_sec=timeout_sec,
        )

    return _on_result


def build_image_source(source_spec: str, allow_fallback: bool) -> ImageSource:
    """Bangun ImageSource utama + wrapper FallbackImageSource bila diperlukan."""
    primary = create_image_source(
        source_spec,
        width=config.CAMERA_WIDTH,
        height=config.CAMERA_HEIGHT,
        timeout_sec=config.SOURCE_TIMEOUT_SEC,
        poll_interval_ms=config.SNAPSHOT_POLL_INTERVAL_MS,
    )
    fallback: Optional[ImageSource] = None
    if allow_fallback and not isinstance(primary, WebcamSource):
        fallback = WebcamSource(
            index=0, width=config.CAMERA_WIDTH, height=config.CAMERA_HEIGHT
        )
    return FallbackImageSource(
        primary=primary,
        fallback=fallback,
        reconnect_delay_sec=config.STREAM_RECONNECT_DELAY_SEC,
    )


def main() -> int:
    args = build_arg_parser().parse_args()
    raw_sources = args.sources if args.sources else config.IMAGE_SOURCES
    parsed_sources = parse_source_specs(raw_sources)
    if not parsed_sources:
        logger.error("Tidak ada sumber gambar yang dikonfigurasi.")
        return 1

    # Fallback otomatis ke webcam 0 hanya aktif pada mode 1 kamera agar tidak bentrok
    allow_fallback = (
        config.FALLBACK_TO_WEBCAM and not args.no_fallback and len(parsed_sources) == 1
    )

    logger.info("Memuat model YuNet & SFace serta dataset wajah...")
    try:
        recognizer = FaceRecognizer(
            yunet_model_path=config.YUNET_MODEL_PATH,
            sface_model_path=config.SFACE_MODEL_PATH,
            dataset_dir=args.dataset,
            cosine_threshold=args.threshold,
            score_threshold=config.YUNET_SCORE_THRESHOLD,
            nms_threshold=config.YUNET_NMS_THRESHOLD,
            top_k=config.YUNET_TOP_K,
        )
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return 1

    uploader: Optional[ImageKitUploader] = None
    if not args.no_upload and config.IMAGEKIT_PRIVATE_KEY:
        blynk_on_result = (
            make_blynk_on_result_callback(
                auth_token=config.BLYNK_AUTH_TOKEN,
                api_base_url=config.BLYNK_API_BASE_URL,
                pin=config.BLYNK_IMAGE_PIN,
                timeout_sec=config.BLYNK_TIMEOUT_SEC,
            )
            if config.BLYNK_AUTH_TOKEN.strip()
            else None
        )
        uploader = ImageKitUploader(
            private_key=config.IMAGEKIT_PRIVATE_KEY,
            upload_url=config.IMAGEKIT_UPLOAD_URL,
            api_url=config.IMAGEKIT_API_URL,
            folder=config.IMAGEKIT_FOLDER,
            upload_on=args.upload_on,
            jpeg_quality=config.IMAGEKIT_JPEG_QUALITY,
            timeout_sec=config.IMAGEKIT_TIMEOUT_SEC,
            retention_hours=config.IMAGEKIT_RETENTION_HOURS,
            cleanup_interval_min=config.IMAGEKIT_CLEANUP_INTERVAL_MIN,
            on_result=blynk_on_result,
        )
        uploader.start()
        if blynk_on_result is not None:
            logger.info(
                "[BLYNK] Callback update Image Gallery aktif | pin=%s",
                config.BLYNK_IMAGE_PIN.strip().upper() or "V5",
            )

    pipelines: List[SourcePipeline] = []

    def handle_door_alert(alert_type: str, detail: str) -> None:
        if uploader is None or not uploader.should_upload("alert"):
            return
        title = f"ALERT: {alert_type}" + (f" ({detail})" if detail else "")
        for p in list(pipelines):
            raw_frame, snap_results = p.get_snapshot()
            if raw_frame is None:
                continue
            annotated = annotate_event_frame(
                frame=raw_frame,
                results=snap_results,
                source_id=p.source_id,
                event_title=title,
                banner_color=(0, 0, 200),
            )
            uploader.enqueue(
                frame=annotated,
                event_type="alert",
                event_label=alert_type,
                source_id=p.source_id,
                tags=("security_alert", detail) if detail else ("security_alert",),
            )

    mqtt_client: Optional[VisionMqttClient] = None
    if not args.dry_run:
        mqtt_client = VisionMqttClient(
            broker_ip=args.broker,
            broker_port=args.port,
            topic=config.TOPIC_VISION_RESULT,
            client_id=config.MQTT_CLIENT_ID,
            keepalive=config.MQTT_KEEPALIVE,
            alert_topic=config.TOPIC_DOOR_ALERT,
            on_door_alert=handle_door_alert if uploader is not None else None,
        )
        mqtt_client.start()
    else:
        logger.info("Mode --dry-run aktif: payload hanya dicetak ke log, tidak dikirim ke MQTT.")

    for source_id, spec in parsed_sources:
        try:
            src = build_image_source(spec, allow_fallback=allow_fallback)
        except ValueError as exc:
            logger.error("[%s] Konfigurasi sumber tidak valid: %s", source_id, exc)
            continue

        tracker = ConfirmationTracker(
            confirm_frames=config.CONFIRM_FRAMES,
            cooldown_ms=config.PUBLISH_COOLDOWN_MS,
            source_id=source_id,
        )
        pipeline = SourcePipeline(source_id=source_id, image_source=src, tracker=tracker)
        if pipeline.start():
            pipelines.append(pipeline)
            logger.info("Sumber aktif: [%s] -> %s", source_id, src.label)
        else:
            logger.error("Gagal membuka sumber [%s]: %s", source_id, spec)

    if not pipelines:
        logger.error("Tidak ada sumber gambar yang berhasil dibuka.")
        if mqtt_client:
            mqtt_client.stop()
        return 1

    logger.info(
        "Vision Node berjalan (%d sumber) | threshold=%.3f | confirm=%d frames | cooldown=%d ms",
        len(pipelines),
        args.threshold,
        config.CONFIRM_FRAMES,
        config.PUBLISH_COOLDOWN_MS,
    )

    window_name = "SmartAccess Vision Node (YuNet + SFace)"

    try:
        while True:
            any_frame_processed = False

            for pipeline in pipelines:
                frame = pipeline.take_latest_frame()
                if frame is None:
                    continue

                any_frame_processed = True
                now = time.monotonic()
                dt = now - pipeline.prev_time
                if dt > 0:
                    pipeline.fps = (
                        0.9 * pipeline.fps + 0.1 * (1.0 / dt)
                        if pipeline.fps > 0
                        else (1.0 / dt)
                    )
                pipeline.prev_time = now

                results = recognizer.recognize_faces(frame)
                pipeline.record_snapshot(frame, results)
                pipeline.upload_gate.observe_frame(results, now_sec=now)
                payloads = pipeline.tracker.update(results, now_ms=now * 1000.0)

                results_by_user = {}
                for res in results:
                    prev = results_by_user.get(res.user)
                    if prev is None or (res.score, res.area) > (prev.score, prev.area):
                        results_by_user[res.user] = res

                for payload in payloads:
                    if args.dry_run:
                        logger.info("[DRY-RUN] %s -> %s", config.TOPIC_VISION_RESULT, payload)
                    elif mqtt_client is not None:
                        mqtt_client.publish_result(payload)

                    if uploader is not None:
                        ev_type = "valid" if payload["face_valid"] else "unknown"
                        if uploader.should_upload(ev_type):
                            user_lbl = str(payload["user"])
                            score_val = float(payload["score"])
                            matched_res = results_by_user.get(user_lbl)
                            bbox = matched_res.bbox if matched_res is not None else (0, 0, 0, 0)
                            reason = pipeline.upload_gate.should_trigger(
                                label=user_lbl,
                                bbox=bbox,
                                frame_shape=frame.shape,
                                now_sec=now,
                            )
                            if reason is None:
                                continue
                            title = (
                                f"FACE_VALID: {user_lbl} ({score_val:.2f}) [{reason}]"
                                if payload["face_valid"]
                                else f"UNKNOWN_FACE ({score_val:.2f}) [{reason}]"
                            )
                            banner_color = (0, 140, 0) if payload["face_valid"] else (0, 90, 220)
                            annotated = annotate_event_frame(
                                frame=frame,
                                results=results,
                                source_id=pipeline.source_id,
                                event_title=title,
                                banner_color=banner_color,
                            )
                            uploader.enqueue(
                                frame=annotated,
                                event_type=ev_type,
                                event_label=user_lbl,
                                source_id=pipeline.source_id,
                                tags=(reason,),
                            )

                if not args.no_gui:
                    draw_overlay(
                        frame=frame,
                        results=results,
                        tracker=pipeline.tracker,
                        mqtt_connected=mqtt_client.is_connected if mqtt_client else False,
                        dry_run=args.dry_run,
                        fps=pipeline.fps,
                        source_id=pipeline.source_id,
                        source_label=pipeline.image_source.label,
                    )
                    pipeline.last_display = frame

            if not args.no_gui:
                tiles = [
                    p.last_display
                    if p.last_display is not None
                    else make_placeholder_tile(p.source_id, p.image_source.label)
                    for p in pipelines
                ]
                canvas = compose_grid(tiles)
                cv2.imshow(window_name, canvas)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    logger.info("Berhenti atas permintaan pengguna.")
                    break
                if key == ord("r"):
                    logger.info("Memuat ulang dataset wajah...")
                    summary = recognizer.load_dataset()
                    for p in pipelines:
                        p.tracker.reset()
                        p.upload_gate.reset()
                    logger.info("Dataset diperbarui: %s", summary)

            if not any_frame_processed:
                time.sleep(0.01)

    except KeyboardInterrupt:
        logger.info("Dihentikan via Ctrl+C.")
    finally:
        for p in pipelines:
            p.stop()
        if not args.no_gui:
            cv2.destroyAllWindows()
        if mqtt_client is not None:
            mqtt_client.stop()
        if uploader is not None:
            uploader.stop()
        logger.info("Vision Node selesai dengan bersih.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
