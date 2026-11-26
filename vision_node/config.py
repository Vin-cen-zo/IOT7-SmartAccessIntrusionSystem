"""Konfigurasi Vision Node (Milik Anggota 1) — mengacu pada kontrak docs/architecture.md."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Koneksi MQTT (sesuaikan IPv4 Laptop di hotspot 2.4 GHz)
MQTT_BROKER_IP = "127.0.0.1"
MQTT_BROKER_PORT = 1883
TOPIC_VISION_RESULT = "security/vision/result"

# Sumber Video: 0 untuk Webcam Laptop, atau URL MJPEG ESP32-CAM saat integrasi maket
# Contoh ESP32-CAM: "http://192.168.43.120:81/stream"
VIDEO_SOURCE = 0

# Parameter Model YuNet + SFace & Anti-Flood
SFACE_COSINE_THRESHOLD = 0.363
CONFIRM_FRAMES = 5
PUBLISH_COOLDOWN_MS = 3000

# Lokasi Model ONNX & Dataset (<username> lowercase ASCII tanpa spasi)
DATASET_DIR = BASE_DIR / "dataset"
YUNET_MODEL_PATH = BASE_DIR / "models" / "face_detection_yunet_2023mar.onnx"
SFACE_MODEL_PATH = BASE_DIR / "models" / "face_recognition_sface_2021dec.onnx"
