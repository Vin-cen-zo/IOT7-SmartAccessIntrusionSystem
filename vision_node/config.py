"""Konfigurasi Vision Node (Milik Anggota 1) — mengacu pada kontrak docs/architecture.md."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Union

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    """Muat file .env lokal (jika ada) tanpa dependensi eksternal."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _parse_video_source(raw: str) -> Union[int, str]:
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    return raw


_load_dotenv(BASE_DIR / ".env")

# Koneksi MQTT (sesuaikan IPv4 Laptop di hotspot 2.4 GHz via .env atau di sini)
MQTT_BROKER_IP: str = os.environ.get("MQTT_BROKER_IP", "127.0.0.1")
MQTT_BROKER_PORT: int = int(os.environ.get("MQTT_BROKER_PORT", "1883"))
MQTT_KEEPALIVE: int = 60
MQTT_CLIENT_ID: str = os.environ.get("MQTT_CLIENT_ID", "vision_node_laptop")
TOPIC_VISION_RESULT: str = "security/vision/result"

# Sumber Video: 0 untuk Webcam Laptop, atau URL MJPEG ESP32-CAM saat integrasi maket
# Contoh ESP32-CAM: "http://192.168.43.120:81/stream"
VIDEO_SOURCE: Union[int, str] = _parse_video_source(os.environ.get("VIDEO_SOURCE", "0"))
FALLBACK_TO_WEBCAM: bool = True
CAMERA_WIDTH: int = 640
CAMERA_HEIGHT: int = 480
STREAM_RECONNECT_DELAY_SEC: float = 2.0

# Parameter Model YuNet + SFace & Anti-Flood (Terkunci oleh docs/architecture.md)
SFACE_COSINE_THRESHOLD: float = float(os.environ.get("SFACE_COSINE_THRESHOLD", "0.363"))
CONFIRM_FRAMES: int = 5
PUBLISH_COOLDOWN_MS: int = 3000

# Parameter Detektor YuNet
YUNET_SCORE_THRESHOLD: float = 0.85
YUNET_NMS_THRESHOLD: float = 0.3
YUNET_TOP_K: int = 5000

# Lokasi Model ONNX & Dataset (<username> lowercase ASCII tanpa spasi)
DATASET_DIR: Path = BASE_DIR / "dataset"
MODELS_DIR: Path = BASE_DIR / "models"
YUNET_MODEL_PATH: Path = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_MODEL_PATH: Path = MODELS_DIR / "face_recognition_sface_2021dec.onnx"
