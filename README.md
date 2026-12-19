# Multi-Factor Smart Access & Distributed Intrusion Detection System

Sistem kontrol akses multi-faktor (Face Recognition + RFID RC522) dan deteksi intrusi/sabotase terdistribusi berbasis ESP32S, FreeRTOS, MQTT, dan Blynk Cloud.

## Team Quick Start
1. Clone repository ini, lalu buka folder proyek langsung di VS Code (`File -> Open Folder`) agar PlatformIO membaca `platformio.ini` proyek ini.
2. Salin `include/secrets.example.h` menjadi `include/secrets.h` dan isi kredensial hotspot `2.4 GHz`, IP broker Mosquitto Laptop, serta token Blynk Cloud (`include/secrets.h` otomatis di-`.gitignore`).
3. Pembagian kepemilikan folder (kerja paralel *zero-conflict*):
   - **Anggota 1**: `vision_node/` (Python YuNet + SFace, Mosquitto Windows, kamera)
   - **Anggota 2**: `src/esp32_door/` (Firmware ESP32S #1 Door & Perimeter Unit)
   - **Anggota 3**: `src/esp32_hub/` (Firmware ESP32S #2 Security Hub & Blynk)
   - **Anggota 4**: `hardware/`, `tests/`, `docs/`, `README.md` (Simulator MQTT, skematik, maket 3D print, dokumentasi)
4. Spesifikasi lengkap dan kontrak terkunci tersedia di [docs/architecture.md](docs/architecture.md).

---

## Introduction
Pengamanan ruang laboratorium, ruang server, maupun ruang penyimpanan perangkat elektronik yang hanya bergantung pada kunci fisik atau satu faktor autentikasi rentan terhadap duplikasi kunci, peminjaman kartu, serta tidak mampu mendeteksi pembobolan atau pemutusan daya secara *real-time*.

Proyek ini membangun **sistem kontrol akses multi-faktor (MFA *Strict 1-to-1*)** yang dipadukan dengan **deteksi intrusi dan sabotase terdistribusi**:
1. **Autentikasi Ganda Berpasangan 1-to-1**: Pintu hanya terbuka jika hasil pengenalan wajah (*Face Recognition* via OpenCV YuNet + SFace) cocok dengan UID kartu RFID RC522 milik pengguna yang sama dalam jendela waktu `15 detik`.
2. **Pemisahan Fisik Unit Pintu & Security Hub**: Unit Pintu (`esp32_door`) dan unit Pos Jaga/Admin (`esp32_hub`) berdiri terpisah tanpa kabel antar-unit, berkomunikasi via MQTT (Mosquitto lokal di jaringan hotspot `2.4 GHz`). Dengan arsitektur ini, pemutusan daya atau pencabutan kabel unit pintu terdeteksi sebagai **`SABOTAGE!`** oleh Security Hub dalam `6–8 detik` (watchdog `7 detik`), sekaligus menyediakan kontrol serta notifikasi jarak jauh via **Blynk Cloud**.

---

## Implementation

### 1. Topologi Perangkat (1 Laptop + 2 NodeMCU ESP32S)
```text
[Laptop: Python Vision (YuNet+SFace, ImageKit) + Mosquitto Broker :1883]
                  |  security/vision/result
                  v
[ESP32S #1: esp32_door] <=== MQTT Dua Arah ===> [ESP32S #2: esp32_hub] ---> [Blynk Cloud V0-V5]
(RC522, SG90, MC-38, SW-420, 3 LED)             (OLED SSD1306, Buzzer 3-pin, 2 LED)
```

### 2. Implementasi Modul Perangkat Lunak & Firmware
- **Vision Node (`vision_node/`)**: Pipeline Python multi-wajah & multi-kamera melalui abstraksi `ImageSource` menggunakan OpenCV **YuNet** (`face_detection_yunet_2023mar.onnx`) dan **SFace** (`face_recognition_sface_2021dec.onnx`, ambang cosine default `0.363`), konfirmasi konsistensi `5 frame` berturut-turut dengan cooldown publish `3000 ms`, publisher `paho-mqtt` v2 ke `security/vision/result` (`QoS 0`, `retain=false`), serta upload snapshot event ke **ImageKit Cloud** untuk dashboard Blynk `V5`.
- **ESP32S #1 — Door & Perimeter Unit (`src/esp32_door/`)**: Firmware berbasis FreeRTOS (`TaskPerimeterRead` prioritas `4`, `TaskDoorControl` & `TaskAccessInput` prioritas `3`, `TaskMQTT` prioritas `2`, `TaskHeartbeat` prioritas `1`) ditambah 3 software timer (`FaceWindowTimer` `15 s`, `AutoLockTimer` `10 s`, `LockoutTimer` `30 s`). Sensor Reed Switch MC-38 (`GPIO 26`) dan SW-420 (`GPIO 34`) menggunakan interrupt GPIO + `IntrusionSem` dengan grace period boot/servo `2000 ms`.
- **ESP32S #2 — Security Hub & Blynk (`src/esp32_hub/`)**: Dirancang dengan 4 task FreeRTOS (`TaskAlarmManager`, `TaskMQTT`, `TaskDisplay`, `TaskBlynk`) dan `HeartbeatWatchdogTimer` (`7000 ms`) untuk membedakan `SABOTAGE!` (broker terhubung, heartbeat pintu hilang) dari `NET_LOST` (koneksi broker Hub terputus), menampilkan 4 baris status pada OLED SSD1306 I2C `0x3C`, membunyikan pola buzzer aktif 3-pin, serta sinkronisasi non-blocking ke Blynk Cloud (`V0`–`V5` dan event `security_alert`).
- **Kontrak 5 Topik MQTT (`include/mqtt_contract.h`)**:
  - `security/vision/result` (`retain=false`) — hasil wajah dari `vision_node/`
  - `security/door/status` (`retain=true`) — sinkronisasi state (`ARMED`, `DISARMED`, `UNLOCKED`, `LOCKOUT`, `ALARM`) dan `door_open`
  - `security/door/alert` (`retain=false`) — alert `FORCED_ENTRY`, `VIBRATION`, `BRUTE_FORCE`
  - `security/door/heartbeat` (`retain=false`) — sinyal hidup tiap `2000 ms`
  - `security/hub/command` (`retain=false`) — perintah jarak jauh `ARM`, `DISARM`, `RESET_ALARM`

### 3. Hardware, Kelistrikan, & Maket 3D Print (`hardware/`)
- **Kelistrikan Kritis**: Servo SG90 (`GPIO 13`) disuplai `+5V` eksternal terpisah (board Arduino 5V USB) dengan *common GND* ke ESP32S #1 untuk mencegah *brownout*; modul RFID RC522 (`GPIO 5/4/18/23/19`) dan OLED SSD1306 (`GPIO 21/22`) memakai `3.3V`.
- **Maket 3D Print (`hardware/cad/`)**: Tersedia 3 berkas `.stl` siap cetak (`01_Security_Hub_Box.stl`, `02_Door_Frame_and_Base.stl`, `03_Door_Leaf_and_Latch.stl`) beserta diagram dan panduan cetak di [hardware/cad/README.md](hardware/cad/README.md).
- **Simulator & Alat Uji (`tests/`)**: Tersedia `tests/mqtt_simulator.py` dan `tests/latency_logger.py` (lihat [tests/README.md](tests/README.md)) untuk uji mandiri node serta pencatatan latensi AC #2–#6 ke `.csv`.

---

## Testing and Evaluation
*(Hasil uji 6 Acceptance Criteria — Akurasi MFA `>= 90%`, Brute Force Lockout `30 ± 0,5 s`, Auto-Lock `10 ± 0,5 s`, Latensi Intrusi `< 2 s`, Deteksi Sabotase `6–8 s`, dan Remote Command `< 2 s` — akan dilengkapi setelah integrasi penuh dan pencatatan via `tests/latency_logger.py`.)*

| Acceptance Criteria | Target | Hasil Uji | Status |
| :--- | :---: | :---: | :---: |
| AC #1 — Akurasi MFA & Wajah | `>= 90%` (jarak 30–60 cm) | *(Menunggu uji integrasi)* | Pending |
| AC #2 — Brute Force Lockout | `30 ± 0,5 s` | *(Menunggu uji integrasi)* | Pending |
| AC #3 — Auto-Lock | `10 ± 0,5 s` | *(Menunggu uji integrasi)* | Pending |
| AC #4 — Latensi Deteksi Intrusi | `< 2 s` | *(Menunggu uji integrasi)* | Pending |
| AC #5 — Deteksi Sabotase | `6–8 s` | *(Menunggu uji integrasi)* | Pending |
| AC #6 — Sinkronisasi Remote Command | `< 2 s` | *(Menunggu uji integrasi)* | Pending |

---

## Conclusion
*(Kesimpulan pencapaian sistem, temuan kalibrasi lapangan, dan rencana pengembangan lanjutan akan dilengkapi setelah pengujian akhir selesai.)*

---

## References
1. Dokumentasi Arsitektur & Kontrak Sistem: [docs/architecture.md](docs/architecture.md)
2. Panduan Mekanik & Maket 3D Print: [hardware/README.md](hardware/README.md), [hardware/cad/README.md](hardware/cad/README.md)
3. OpenCV Zoo — YuNet (`face_detection_yunet_2023mar.onnx`) & SFace (`face_recognition_sface_2021dec.onnx`)
4. Eclipse Paho MQTT Python Client (`paho-mqtt >= 2.0.0`) & Eclipse Mosquitto Broker
5. Firmware Libraries (`platformio.ini`): `PubSubClient @ ^2.8`, `ArduinoJson @ ^7.0.4`, `ESP32Servo @ ^3.0.5`, `MFRC522 @ ^1.4.11`, `Blynk @ ^1.3.2`, `Adafruit SSD1306 @ ^2.5.13`, `Adafruit GFX Library @ ^1.11.11`
