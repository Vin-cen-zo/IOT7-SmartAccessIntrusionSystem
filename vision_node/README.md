# Vision Node (`vision_node/`) — Anggota 1

Modul deteksi & pengenalan wajah berbasis **OpenCV YuNet + SFace** yang mem-publish hasil autentikasi ke MQTT broker lokal pada topik `security/vision/result` (`QoS 0`, `retain = false`) sesuai kontrak `docs/architecture.md`.

---

## Struktur Modul

| File | Fungsi |
| :--- | :--- |
| `vision.ps1` / `vision.bat` | CLI launcher shell yang otomatis memuat (atau membuat) `.venv` lalu menjalankan menu atau subcommand |
| `launcher.py` | Menu interaktif terpadu untuk menjalankan Vision Node, enroll dataset, unduh model, tes, dan edit `.env` |
| `main.py` | Entry point utama: menangkap video (Webcam / ESP32-CAM), menjalankan YuNet+SFace, konfirmasi 5 frame + cooldown 3000 ms, dan publish MQTT |
| `config.py` | Konstanta kalibrasi lokal (`SFACE_COSINE_THRESHOLD`, `VIDEO_SOURCE`, broker MQTT) dengan dukungan override dari `.env` |
| `recognizer.py` | Wrapper OpenCV `FaceDetectorYN` (YuNet) + `FaceRecognizerSF` (SFace) multi-wajah dan pemuatan embedding `dataset/<username>/*.jpg` |
| `confirmation.py` | State tracker multi-wajah untuk konfirmasi `5` frame berturut-turut & anti-flood cooldown `3000 ms` (memprioritaskan wajah terdaftar di atas `unknown`) |
| `mqtt_client.py` | Klien `paho-mqtt` v2 (`CallbackAPIVersion.VERSION2`) non-blocking dengan `QoS 0` dan `retain=False` |
| `download_models.py` | Skrip pengunduh model ONNX resmi OpenCV Zoo ke `vision_node/models/` |
| `enroll.py` | Utilitas perekaman 3–5 foto wajah user ke `vision_node/dataset/<username>/` |
| `test_vision_node.py` | Unit test kontrak MQTT, logika 5-frame + cooldown, dan smoke test model ONNX |

---

## 1. Setup Mosquitto Broker (Windows)

1. Tambahkan dua baris berikut ke `mosquitto.conf`:
   ```text
   listener 1883 0.0.0.0
   allow_anonymous true
   ```
2. Buka aturan *inbound* **TCP port `1883`** di Windows Defender Firewall.
3. Jalankan broker:
   ```powershell
   mosquitto -c <path>\mosquitto.conf -v
   ```

---

## 2. Setup Python Virtual Environment (Python 3.11 / 3.12)

Menggunakan `uv` (disarankan) atau `python`:

```powershell
cd vision_node
uv venv --python 3.12 .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Salin template konfigurasi lokal (opsional, file `.env` sudah di-`.gitignore`):

```powershell
copy .env.example .env
```

---

## 3. Unduh Model ONNX & Rekam Dataset Wajah

1. Unduh model YuNet (`face_detection_yunet_2023mar.onnx`) dan SFace (`face_recognition_sface_2021dec.onnx`):
   ```powershell
   python download_models.py
   ```
2. Rekam 3–5 foto wajah jelas per user (jarak 30–60 cm, `<username>` lowercase ASCII tanpa spasi sesuai `include/config.h`):
   ```powershell
   python enroll.py --user andi --count 5
   python enroll.py --user budi --count 5
   ```
   *(Tambahkan `--auto` jika ingin pengambilan foto otomatis setiap 1.5 detik saat wajah terdeteksi.)*

---

## 4. Menjalankan Vision Node

### Cara Tercepat: CLI Launcher (Auto-Load `.venv`)
Tidak perlu aktivasi `.venv` manual — cukup jalankan dari PowerShell atau CMD (bisa langsung dari root repo maupun dari folder `vision_node/`):
```powershell
.\vision_node\vision.ps1                       # Buka menu interaktif
.\vision_node\vision.ps1 run                   # Jalankan Vision Node (MQTT Live)
.\vision_node\vision.ps1 dry-run               # Uji lokal tanpa broker MQTT
.\vision_node\vision.ps1 enroll --user andi    # Rekam dataset wajah user
.\vision_node\vision.ps1 download              # Unduh model ONNX
.\vision_node\vision.ps1 test                  # Jalankan unit & smoke test
```
*(Di CMD / double-click Windows, gunakan `vision_node\vision.bat` dengan subcommand yang sama. Jika `.venv` belum ada, skrip otomatis membuatnya.)*

### Mode Normal (Webcam Laptop → Mosquitto)
```powershell
python main.py
```

### Mode Uji Lokal Tanpa Broker (`--dry-run`)
```powershell
python main.py --dry-run
```

### Mode Integrasi Maket (ESP32-CAM MJPEG Stream)
Ubah `VIDEO_SOURCE` di `vision_node/.env` atau `vision_node/config.py`, atau lewat argumen CLI:
```powershell
python main.py --source http://192.168.43.120:81/stream --broker 192.168.43.100
```
*(Jika stream ESP32-CAM gagal/putus, sistem otomatis fallback ke Webcam Laptop `0` kecuali `--no-fallback` diberikan.)*

Pintasan keyboard saat jendela preview aktif:
- `R`: Muat ulang dataset wajah tanpa restart program.
- `Q` / `ESC`: Keluar dengan bersih.

---

## 5. Verifikasi Mandiri

1. Jalankan unit test:
   ```powershell
   python -m unittest test_vision_node.py -v
   ```
2. Pantau payload JSON di Mosquitto secara real-time:
   ```powershell
   mosquitto_sub -h 127.0.0.1 -t "security/vision/result" -v
   ```
   Contoh output:
   ```text
   security/vision/result {"face_valid":true,"user":"andi","score":0.6214}
   security/vision/result {"face_valid":false,"user":"unknown","score":0.2145}
   ```
