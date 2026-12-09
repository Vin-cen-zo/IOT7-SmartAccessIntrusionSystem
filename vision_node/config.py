"""Konfigurasi Vision Node (Milik Anggota 1) — mengacu pada kontrak docs/architecture.md."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Union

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


def _parse_source_spec(raw: str) -> Union[int, str]:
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
TOPIC_DOOR_ALERT: str = "security/door/alert"

# Sumber Gambar Abstrak (mendukung 1 sumber atau multi-sumber dipisah koma):
# - Webcam lokal            : 0 atau "webcam:0"
# - ESP32-CAM MJPEG stream  : "http://192.168.43.120:81/stream" atau "mjpeg:http://..."
# - ESP32-CAM JPEG snapshot : "http://192.168.43.120/capture" atau "snapshot:http://..."
# - HTTP Push server Laptop : "http-push://0.0.0.0:8080/frame" atau "push:8080"
# - File/folder uji lokal   : "file:dataset/andi" atau path lokal
# - Multi-kamera bernama    : "front=0,side=http://192.168.43.120:81/stream"
_RAW_SOURCES = os.environ.get(
    "IMAGE_SOURCES",
    os.environ.get("IMAGE_SOURCE", os.environ.get("VIDEO_SOURCE", "0")),
)
IMAGE_SOURCES: List[str] = [s.strip() for s in _RAW_SOURCES.split(",") if s.strip()] or ["0"]
IMAGE_SOURCE: Union[int, str] = _parse_source_spec(IMAGE_SOURCES[0])
VIDEO_SOURCE: Union[int, str] = IMAGE_SOURCE  # Alias kompatibilitas kontrak

FALLBACK_TO_WEBCAM: bool = True
CAMERA_WIDTH: int = 640
CAMERA_HEIGHT: int = 480
GRID_TILE_WIDTH: int = 640
GRID_TILE_HEIGHT: int = 360
SOURCE_TIMEOUT_SEC: float = 5.0
SNAPSHOT_POLL_INTERVAL_MS: int = 100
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

# Upload Gambar Event Beranotasi ke ImageKit (opsional; kredensial wajib di .env)
IMAGEKIT_PRIVATE_KEY: str = os.environ.get("IMAGEKIT_PRIVATE_KEY", "")
IMAGEKIT_UPLOAD_URL: str = os.environ.get(
    "IMAGEKIT_UPLOAD_URL", "https://upload.imagekit.io/api/v1/files/upload"
)
IMAGEKIT_API_URL: str = os.environ.get(
    "IMAGEKIT_API_URL", "https://api.imagekit.io/v1"
)
IMAGEKIT_FOLDER: str = os.environ.get("IMAGEKIT_FOLDER", "/smart-access/events")
# Pilihan pemicu: "all", "none", atau kombinasi dipisah koma dari "valid,unknown,alert"
IMAGEKIT_UPLOAD_ON: str = os.environ.get("IMAGEKIT_UPLOAD_ON", "all")
IMAGEKIT_JPEG_QUALITY: int = int(os.environ.get("IMAGEKIT_JPEG_QUALITY", "85"))
IMAGEKIT_TIMEOUT_SEC: float = float(os.environ.get("IMAGEKIT_TIMEOUT_SEC", "10.0"))
# Retensi & pembersihan otomatis gambar lama (jam; <= 0 menonaktifkan cleanup)
IMAGEKIT_RETENTION_HOURS: float = float(os.environ.get("IMAGEKIT_RETENTION_HOURS", "24"))
IMAGEKIT_CLEANUP_INTERVAL_MIN: float = float(
    os.environ.get("IMAGEKIT_CLEANUP_INTERVAL_MIN", "60")
)
# Event gate agar upload jarang & hanya saat pertama terlihat atau gerak signifikan
IMAGEKIT_MIN_UPLOAD_INTERVAL_SEC: float = float(
    os.environ.get("IMAGEKIT_MIN_UPLOAD_INTERVAL_SEC", "15")
)
IMAGEKIT_PRESENCE_TIMEOUT_SEC: float = float(
    os.environ.get("IMAGEKIT_PRESENCE_TIMEOUT_SEC", "30")
)
IMAGEKIT_MOVEMENT_THRESHOLD: float = float(
    os.environ.get("IMAGEKIT_MOVEMENT_THRESHOLD", "0.15")
)

# Integrasi Blynk Cloud Image Gallery V5 via HTTPS REST API (opsional; token wajib di .env)
BLYNK_AUTH_TOKEN: str = os.environ.get("BLYNK_AUTH_TOKEN", "")
BLYNK_API_BASE_URL: str = os.environ.get(
    "BLYNK_API_BASE_URL", "https://blynk.cloud/external/api"
)
BLYNK_IMAGE_PIN: str = os.environ.get("BLYNK_IMAGE_PIN", "v5")
BLYNK_TIMEOUT_SEC: float = float(os.environ.get("BLYNK_TIMEOUT_SEC", "8.0"))
