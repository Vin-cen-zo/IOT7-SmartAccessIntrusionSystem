# Vision Node (`vision_node/`) — Anggota 1

Modul deteksi & pengenalan wajah berbasis **OpenCV YuNet + SFace** yang mem-publish hasil autentikasi ke MQTT broker lokal pada topik `security/vision/result` (`QoS 0`, `retain = false`) sesuai kontrak `docs/architecture.md`.

---

## Struktur Modul

| File | Fungsi |
| :--- | :--- |
| `vision.ps1` / `vision.bat` | CLI launcher shell yang otomatis memuat (atau membuat) `.venv` lalu menjalankan menu atau subcommand |
| `launcher.py` | Menu interaktif terpadu untuk menjalankan Vision Node, enroll dataset, unduh model, tes, dan edit `.env` |
| `main.py` | Entry point utama: membaca frame dari `ImageSource`, menjalankan YuNet+SFace, konfirmasi 5 frame + cooldown 3000 ms, dan publish MQTT |
| `image_source.py` | Abstraksi `ImageSource` + implementasi Webcam, ESP32-CAM MJPEG stream, HTTP JPEG snapshot, HTTP Push server (`POST /frame`), file/folder lokal, dan `FallbackImageSource` |
| `imagekit_uploader.py` | Uploader asinkron non-blocking untuk mengunggah frame event beranotasi ke ImageKit (`valid`, `unknown`, `alert`) |
| `config.py` | Konstanta kalibrasi lokal (`SFACE_COSINE_THRESHOLD`, `IMAGE_SOURCES`, broker MQTT, ImageKit) dengan dukungan override dari `.env` |
| `recognizer.py` | Wrapper OpenCV `FaceDetectorYN` (YuNet) + `FaceRecognizerSF` (SFace) multi-wajah dan pemuatan embedding `dataset/<username>/*.jpg` |
| `confirmation.py` | State tracker multi-wajah untuk konfirmasi `5` frame berturut-turut & anti-flood cooldown `3000 ms` (memprioritaskan wajah terdaftar di atas `unknown`) |
| `mqtt_client.py` | Klien `paho-mqtt` v2 (`CallbackAPIVersion.VERSION2`) non-blocking dengan `QoS 0` dan `retain=False` |
| `download_models.py` | Skrip pengunduh model ONNX resmi OpenCV Zoo ke `vision_node/models/` |
| `enroll.py` | Utilitas perekaman 3–5 foto wajah user ke `vision_node/dataset/<username>/` |
| `mosquitto.conf` | Konfigurasi Mosquitto Broker lokal (`listener 1883 0.0.0.0`, `allow_anonymous true`) |
| `test_vision_node.py` | Unit test kontrak MQTT, logika 5-frame + cooldown, dan smoke test model ONNX |

---

## 1. Setup Mosquitto Broker (Windows)

1. File konfigurasi siap pakai tersedia di `vision_node/mosquitto.conf`:
   ```text
   listener 1883 0.0.0.0
   allow_anonymous true
   ```
2. Buka aturan *inbound* **TCP port `1883`** di Windows Defender Firewall.
3. Jalankan broker dari root repo:
   ```powershell
   mosquitto -c vision_node\mosquitto.conf -v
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

### Sumber Gambar Abstrak & Multi-Kamera (`IMAGE_SOURCES` / `--source`)
Semua sumber gambar menggunakan antarmuka `ImageSource` yang sama dan dapat dijalankan **satu atau beberapa kamera sekaligus** (masing-masing dengan reader thread, tracker konfirmasi, cooldown per-user, dan tile grid preview independen):

| Mode | Contoh Nilai `--source` / `IMAGE_SOURCES` | Keterangan |
| :--- | :--- | :--- |
| **Webcam Laptop** | `0` atau `webcam:0` | Default development & target fallback otomatis (mode 1 kamera) |
| **ESP32-CAM MJPEG** | `http://192.168.43.120:81/stream` atau `mjpeg:http://...` | Pembaca latest-frame non-blocking (latensi rendah) |
| **ESP32-CAM Snapshot** | `http://192.168.43.120/capture` atau `snapshot:http://...` | Polling endpoint JPEG berkala (`/capture`, `/jpg`) |
| **HTTP Push Server** | `http-push://0.0.0.0:8080/frame` atau `push:8080` | ESP32-CAM mengirim `HTTP POST` body JPEG ke Laptop (`GET /health` untuk cek status) |
| **File / Folder Lokal** | `file:dataset/andi` atau path gambar/video | Uji offline & evaluasi akurasi AC #1 |
| **Multi-Kamera** | `front=0,side=http://192.168.43.120:81/stream` | Dipisah koma atau ulangi flag `--source`; nama `<id>=<spec>` opsional (default `cam_1`, `cam_2`, ...) |

Contoh menjalankan multi-kamera & multi-hasil keamanan:
```powershell
.\vision_node\vision.ps1 run --source front=0 --source side=http://192.168.43.120:81/stream
.\vision_node\vision.ps1 run --source "front=http://192.168.43.120:81/stream,back=http://192.168.43.121/capture"
```
Setiap hasil terkonfirmasi dipublish ke `security/vision/result` dengan field `"source"` tambahan yang *backward-compatible* dengan ESP32 #1:
```text
security/vision/result {"face_valid":true,"user":"andi","score":0.6214,"source":"front"}
security/vision/result {"face_valid":true,"user":"budi","score":0.5891,"source":"side"}
```

### Upload Gambar Event Beranotasi ke ImageKit (Opsional)
Atur kredensial ImageKit di `vision_node/.env` (file `.env` sudah di-`.gitignore`):
```text
IMAGEKIT_PRIVATE_KEY=private_xxxxxxxxxxxx
IMAGEKIT_FOLDER=/smart-access/events
IMAGEKIT_UPLOAD_ON=all
IMAGEKIT_RETENTION_HOURS=24
IMAGEKIT_MIN_UPLOAD_INTERVAL_SEC=15
IMAGEKIT_PRESENCE_TIMEOUT_SEC=30
IMAGEKIT_MOVEMENT_THRESHOLD=0.15
```
- **Pemicu (`IMAGEKIT_UPLOAD_ON`)**: `all`, `none`, atau kombinasi koma dari `valid`, `unknown`, dan `alert` (`FORCED_ENTRY` / `VIBRATION` / `BRUTE_FORCE` dari `security/door/alert`).
- **Event-Only Gate**: Upload wajah hanya terjadi ketika seseorang **pertama kali terdeteksi** (`first_seen`, atau kembali setelah absen `>= 30 dtk`) atau mengalami **pergerakan signifikan** (`movement` setelah jeda minimal `15 dtk`), sehingga tidak mengunggah berulang-ulang saat orang diam di depan kamera.
- **Auto-Cleanup Retensi**: Gambar pada `IMAGEKIT_FOLDER` yang lebih tua dari `IMAGEKIT_RETENTION_HOURS` (default `24 jam`; set `0` untuk menonaktifkan) dihapus otomatis secara berkala di latar belakang.
- Upload & cleanup berjalan asinkron di thread terpisah sehingga tidak menghambat FPS deteksi wajah maupun publish MQTT. Gunakan `--no-upload` atau `--upload-on unknown,alert` untuk override lewat CLI.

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
