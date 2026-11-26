# Vision Node (`vision_node/`) — Anggota 1

## 1. Setup Mosquitto Broker (Windows)
1. Tambahkan dua baris berikut ke `mosquitto.conf`:
   ```text
   listener 1883 0.0.0.0
   allow_anonymous true
   ```
2. Buka aturan *inbound* **TCP port `1883`** di Windows Defender Firewall.
3. Jalankan broker: `mosquitto -c <path>\mosquitto.conf -v`.

## 2. Setup Python Virtual Environment (Python 3.11 / 3.12)
```powershell
cd vision_node
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 3. Model & Dataset
- Letakkan model ONNX OpenCV Zoo di `vision_node/models/`:
  - `face_detection_yunet_2023mar.onnx`
  - `face_recognition_sface_2021dec.onnx`
- Simpan 3–5 foto wajah jelas per user pada `vision_node/dataset/<username>/*.jpg` (`<username>` lowercase ASCII tanpa spasi, sama dengan `include/config.h`).
