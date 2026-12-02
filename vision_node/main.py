"""Entry point Vision Node: OpenCV YuNet + SFace -> MQTT `security/vision/result`."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Optional, Sequence, Union

import cv2

import config
from confirmation import ConfirmationTracker, RecognitionResult
from mqtt_client import VisionMqttClient
from recognizer import FaceRecognizer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("vision_node")


def parse_source(raw: str) -> Union[int, str]:
    raw = raw.strip()
    return int(raw) if raw.isdigit() else raw


def open_video_capture(
    source: Union[int, str],
    width: int = config.CAMERA_WIDTH,
    height: int = config.CAMERA_HEIGHT,
) -> cv2.VideoCapture:
    """Buka sumber video (Webcam index int atau URL MJPEG ESP32-CAM)."""
    if isinstance(source, int):
        # Di Windows, CAP_DSHOW sering lebih cepat dan stabil untuk webcam lokal
        if sys.platform == "win32":
            cap = cv2.VideoCapture(source, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(source)
        else:
            cap = cv2.VideoCapture(source)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        return cap

    cap = cv2.VideoCapture(source)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def draw_overlay(
    frame,
    results: Sequence[RecognitionResult],
    tracker: ConfirmationTracker,
    mqtt_connected: bool,
    dry_run: bool,
    fps: float,
    source_label: str,
) -> None:
    """Gambar bounding box, skor cosine, progress konfirmasi 5 frame, dan status MQTT."""
    h, w = frame.shape[:2]

    # Header bar
    cv2.rectangle(frame, (0, 0), (w, 34), (25, 25, 25), -1)
    if dry_run:
        mqtt_text = "MQTT: DRY-RUN"
        mqtt_color = (0, 215, 255)
    elif mqtt_connected:
        mqtt_text = "MQTT: OK"
        mqtt_color = (80, 220, 80)
    else:
        mqtt_text = "MQTT: OFF"
        mqtt_color = (80, 80, 240)

    cv2.putText(
        frame,
        mqtt_text,
        (10, 23),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        mqtt_color,
        2,
    )
    cv2.putText(
        frame,
        f"SRC: {source_label} | Faces: {len(results)} | FPS: {fps:.1f}",
        (170, 23),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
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
            0.62,
            color,
            2,
        )

    # Footer bar: progress konfirmasi & cooldown
    cv2.rectangle(frame, (0, h - 30), (w, h), (25, 25, 25), -1)
    rem_ms = tracker.cooldown_remaining_ms()
    if rem_ms > 0:
        status_str = f"Cooldown: {rem_ms / 1000.0:.1f}s | [R] Reload Dataset | [Q] Quit"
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
        0.5,
        (230, 230, 230),
        1,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Vision Node (YuNet + SFace) -> MQTT security/vision/result"
    )
    parser.add_argument(
        "--source",
        type=str,
        default=str(config.VIDEO_SOURCE),
        help="Index webcam (mis. 0) atau URL MJPEG ESP32-CAM",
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
        help="Nonaktifkan fallback otomatis ke webcam 0 jika stream ESP32-CAM gagal",
    )
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    video_source = parse_source(args.source)
    allow_fallback = config.FALLBACK_TO_WEBCAM and not args.no_fallback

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

    tracker = ConfirmationTracker(
        confirm_frames=config.CONFIRM_FRAMES,
        cooldown_ms=config.PUBLISH_COOLDOWN_MS,
    )

    mqtt_client: Optional[VisionMqttClient] = None
    if not args.dry_run:
        mqtt_client = VisionMqttClient(
            broker_ip=args.broker,
            broker_port=args.port,
            topic=config.TOPIC_VISION_RESULT,
            client_id=config.MQTT_CLIENT_ID,
            keepalive=config.MQTT_KEEPALIVE,
        )
        mqtt_client.start()
    else:
        logger.info("Mode --dry-run aktif: payload hanya dicetak ke log, tidak dikirim ke MQTT.")

    active_source: Union[int, str] = video_source
    cap = open_video_capture(active_source)
    if not cap.isOpened() and isinstance(active_source, str) and allow_fallback:
        logger.warning(
            "Gagal membuka stream '%s'. Fallback otomatis ke Webcam Laptop (0)...",
            active_source,
        )
        active_source = 0
        cap = open_video_capture(active_source)

    if not cap.isOpened():
        logger.error("Gagal membuka sumber video: %s", active_source)
        if mqtt_client:
            mqtt_client.stop()
        return 1

    source_label = "WEBCAM:0" if active_source == 0 else str(active_source)
    logger.info(
        "Vision Node berjalan | source=%s | threshold=%.3f | confirm=%d frames | cooldown=%d ms",
        source_label,
        args.threshold,
        config.CONFIRM_FRAMES,
        config.PUBLISH_COOLDOWN_MS,
    )

    window_name = "SmartAccess Vision Node (YuNet + SFace)"
    prev_time = time.monotonic()
    fps = 0.0
    read_failures = 0

    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                read_failures += 1
                if read_failures >= 15:
                    logger.warning(
                        "Stream '%s' terputus. Mencoba reconnect dalam %.1f detik...",
                        active_source,
                        config.STREAM_RECONNECT_DELAY_SEC,
                    )
                    cap.release()
                    time.sleep(config.STREAM_RECONNECT_DELAY_SEC)
                    cap = open_video_capture(active_source)
                    if not cap.isOpened() and isinstance(active_source, str) and allow_fallback:
                        logger.warning("Reconnect stream gagal. Fallback ke Webcam Laptop (0).")
                        active_source = 0
                        source_label = "WEBCAM:0"
                        cap = open_video_capture(active_source)
                    read_failures = 0
                else:
                    time.sleep(0.05)
                continue

            read_failures = 0
            now = time.monotonic()
            dt = now - prev_time
            if dt > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / dt) if fps > 0 else (1.0 / dt)
            prev_time = now

            results = recognizer.recognize_all_faces(frame)
            payload = tracker.update_many(results, now_ms=now * 1000.0)

            if payload is not None:
                if args.dry_run:
                    logger.info("[DRY-RUN] %s -> %s", config.TOPIC_VISION_RESULT, payload)
                elif mqtt_client is not None:
                    mqtt_client.publish_result(payload)

            if not args.no_gui:
                draw_overlay(
                    frame=frame,
                    results=results,
                    tracker=tracker,
                    mqtt_connected=mqtt_client.is_connected if mqtt_client else False,
                    dry_run=args.dry_run,
                    fps=fps,
                    source_label=source_label,
                )
                cv2.imshow(window_name, frame)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    logger.info("Berhenti atas permintaan pengguna.")
                    break
                if key == ord("r"):
                    logger.info("Memuat ulang dataset wajah...")
                    summary = recognizer.load_dataset()
                    tracker.reset()
                    logger.info("Dataset diperbarui: %s", summary)

    except KeyboardInterrupt:
        logger.info("Dihentikan via Ctrl+C.")
    finally:
        cap.release()
        if not args.no_gui:
            cv2.destroyAllWindows()
        if mqtt_client is not None:
            mqtt_client.stop()
        logger.info("Vision Node selesai dengan bersih.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
