# Multi-Factor Smart Access & Distributed Intrusion Detection System

Sistem kontrol akses multi-faktor (**Face Recognition + RFID RC522**) dan deteksi intrusi/sabotase terdistribusi berbasis **ESP32S, FreeRTOS, MQTT, dan Blynk Cloud** — Proyek Akhir Kelompok 7, Praktikum Sistem Waktu Nyata & IoT 2026, Departemen Teknik Elektro, Universitas Indonesia.

### Tim Pengembang (Kelompok 7)
| Anggota | Peran & Kepemilikan Eksklusif | Nama | NPM |
| :--- | :--- | :--- | :--- |
| **Anggota 1** | `vision_node/` (YuNet + SFace, Mosquitto, kamera, ImageKit/V5) | Carlsson Khovis *(Ketua)* | `2406347853` |
| **Anggota 2** | `src/esp32_door/` (Firmware ESP32S #1 Door & Perimeter Unit) | Marshal Aufa Diliyana | `2406346913` |
| **Anggota 3** | `src/esp32_hub/` (Firmware ESP32S #2 Security Hub & Blynk Cloud) | Vincenzo Fabian Tisila | `2406354215` |
| **Anggota 4** | `hardware/`, `tests/`, `docs/`, `README.md` (Simulator MQTT, CAD/skematik, dokumentasi) | Muhamad Rifqi Fadil Itsnain | `2406355306` |

*Asisten Laboratorium Pembimbing: Alexander Christhian (AX)*

---

## Team Quick Start
1. Clone repository ini, lalu buka folder proyek langsung di VS Code (`File -> Open Folder`) agar PlatformIO membaca `platformio.ini` proyek ini.
2. Salin `include/secrets.example.h` menjadi `include/secrets.h`, lalu isi kredensial hotspot `2.4 GHz`, IP broker MQTT laptop, dan token Blynk Cloud (`include/secrets.h` otomatis di-`.gitignore`).
3. Jalankan broker MQTT lokal (`mosquitto -c vision_node/mosquitto.conf -v`), unggah environment `esp32_door` ke ESP32S #1 dan `esp32_hub` ke ESP32S #2 melalui PlatformIO, lalu jalankan `.\vision_node\vision.ps1 run`.
4. Untuk uji mandiri tanpa perangkat lengkap, jalankan simulator dan logger pada folder [tests/](tests/README.md).
5. Spesifikasi lengkap dan kontrak terkunci tersedia di [docs/architecture.md](docs/architecture.md).

---

## Introduction

Pengamanan ruang laboratorium, ruang server, maupun ruang penyimpanan perangkat bernilai tinggi yang hanya mengandalkan kunci mekanis atau satu faktor autentikasi (kartu saja) rentan terhadap duplikasi, peminjaman kartu, serta tidak mampu mendeteksi pembobolan paksa maupun pemutusan daya secara *real-time*. Ketika kontroler pintu tunggal ikut dimatikan, alarm gagal berbunyi (*blind-spot sabotase*).

Proyek ini menghadirkan **sistem kontrol akses multi-faktor (MFA *Strict 1-to-1*)** yang dipadukan dengan **deteksi intrusi dan sabotase terdistribusi**:

1. **Autentikasi Ganda Berpasangan 1-to-1**: Pintu hanya terbuka jika hasil pengenalan wajah (*Face Recognition* via OpenCV YuNet + SFace) cocok dengan UID kartu RFID RC522 milik pengguna yang sama dalam jendela waktu `15 detik`. Percobaan gagal beruntun `3×` memicu `LOCKOUT` selama `30 detik`.
2. **Pemisahan Fisik Unit Pintu & Security Hub**: Unit Pintu (`esp32_door`) dan unit Pos Jaga/Admin (`esp32_hub`) berdiri terpisah tanpa kabel antar-unit, berkomunikasi lewat MQTT pada jaringan lokal `2.4 GHz`. Pemutusan daya unit pintu saat `ARMED` terdeteksi sebagai **`SABOTAGE!`** oleh Security Hub melalui watchdog heartbeat `7000 ms`, tanpa memicu *false alarm* saat koneksi broker Hub sendiri yang terputus (`NET_LOST`).
3. **Deteksi Intrusi Perimeter & Penegakan Pintu Tertutup**: Sensor magnetik Reed Switch MC-38 dan sensor getar SW-420 memicu alarm *real-time* saat `ARMED`. Pintu yang masih terbuka saat boot, `ARM`, atau `RESET_ALARM` juga langsung dievaluasi pasca-*grace period* `2000 ms` sehingga memicu peringatan sampai pintu ditutup kembali.
4. **Monitoring & Kontrol Dua Arah**: Panel lokal fail-safe OLED SSD1306 `0.96"` (`0x3C`) dan buzzer aktif tetap berjalan tanpa internet, sementara Blynk Cloud menyediakan kontrol `ARM`/`DISARM`/`RESET_ALARM`, status perangkat, serta notifikasi event.

---

## Implementation

### 1. Topologi Sistem (1 Laptop + 2 NodeMCU ESP32S)
```text
[Laptop: Python Vision Node (YuNet + SFace, ImageKit) + MQTT Broker :1883]
                        |  security/vision/result
                        v
[ESP32S #1: esp32_door] <=== MQTT Dua Arah ===> [ESP32S #2: esp32_hub] ---> [Blynk Cloud V0-V5]
(RC522, SG90, MC-38, SW-420, 3 LED)             (OLED SSD1306, Buzzer 2-pin, 2 LED)
```

### 2. Perangkat Lunak & Firmware
- **Vision Node (`vision_node/`)**: Pipeline Python multi-wajah dan multi-kamera melalui abstraksi `ImageSource` (ESP32-CAM USB serial, MJPEG Wi-Fi `:81/stream`, atau webcam/file lokal). Deteksi menggunakan **YuNet** (`face_detection_yunet_2023mar.onnx`) dan ekstraksi/pencocokan embedding menggunakan **SFace** (`face_recognition_sface_2021dec.onnx`, ambang cosine default `0.363`). Hasil wajib konsisten `5 frame` berturut-turut dengan cooldown publish `3000 ms` ke `security/vision/result` (`QoS 0`, `retain=false`), serta mendukung unggah snapshot event ke **ImageKit CDN** dan pembaruan Blynk `V5` via HTTPS REST API.
- **ESP32S #1 — Door & Perimeter Unit (`src/esp32_door/`)**:
  - **5 FreeRTOS Task**: `TaskPerimeterRead` (prioritas `4`), `TaskDoorControl` (`3`), `TaskAccessInput` (`3`), `TaskMQTT` (`2`), dan `TaskHeartbeat` (`1`).
  - **3 Software Timer**: `FaceWindowTimer` (`15 s`), `AutoLockTimer` (`10 s`), dan `LockoutTimer` (`30 s`).
  - **Proteksi Perimeter**: Interrupt GPIO `IntrusionSem` pada Reed Switch MC-38 (`GPIO 26`, `INPUT_PULLUP`, `REED_OPEN_STATE = HIGH`) dan SW-420 (`GPIO 34`, `RISING`), ditambah evaluasi berkala `evaluateReedPerimeter()` agar pintu yang masih terbuka saat boot/`ARM`/`RESET_ALARM` pasca-*grace* `2000 ms` memicu `ALARM`.
  - **Pairing RFID Aktif (`include/config.h`)**: `D255F006` (`marshal`, kartu fisik) dan `AA3F6906` (`andi`, gantungan kunci).
- **ESP32S #2 — Security Hub & Blynk (`src/esp32_hub/`)**:
  - **4 FreeRTOS Task**: `TaskAlarmManager` (prioritas `4`), `TaskMQTT` (`3`), `TaskDisplay` (`2`), dan `TaskBlynk` (`1`, `Blynk.config()` non-blocking).
  - **Anti-Sabotase**: `HeartbeatWatchdogTimer` (`7000 ms`) membedakan `SABOTAGE!` (broker MQTT terhubung, heartbeat pintu hilang) dari `NET_LOST` (koneksi MQTT Hub sendiri terputus).
  - **Output Lokal & Cloud**: OLED SSD1306 `128×64` (`0x3C`, 4 baris status), buzzer 2-pin aktif (`GPIO 25`, `BUZZER_ACTIVE_LEVEL = HIGH`), LED Merah (`GPIO 26`) & Hijau (`GPIO 27`), serta Datastream Blynk `V0` (Arm/Disarm), `V1` (Reset Alarm), `V2` (System State), `V3` (Last Event), `V4` (Door Online), `V5` (Snapshot Gallery), dan event `security_alert`.

### 3. Kontrak 5 Topik MQTT (`include/mqtt_contract.h`, QoS 0)
| Topik | Arah | `retain` | Fungsi Utama |
| :--- | :--- | :---: | :--- |
| `security/vision/result` | Laptop → Door | `false` | Hasil verifikasi wajah (`face_valid`, `user`, `score`) |
| `security/door/status` | Door → Hub | `true` | Sinkronisasi state (`ARMED`, `DISARMED`, `UNLOCKED`, `LOCKOUT`, `ALARM`), `user`, `door_open` |
| `security/door/alert` | Door → Hub & PC | `false` | Alert `FORCED_ENTRY`, `VIBRATION`, `BRUTE_FORCE` |
| `security/door/heartbeat` | Door → Hub (`2 s`) | `false` | Detak hidup Unit Pintu untuk watchdog sabotase |
| `security/hub/command` | Hub → Door | `false` | Perintah jarak jauh `ARM`, `DISARM`, `RESET_ALARM` |

Hanya `security/door/status` yang menggunakan `retain=true` agar Security Hub langsung sinkron saat boot tanpa memicu ulang event/perintah lama.

### 4. Mapping Pinout Terkunci (`include/config.h`) & Hardware
| Node | Komponen | Pin ESP32S | Catatan Kelistrikan |
| :--- | :--- | :--- | :--- |
| **Door (#1)** | RFID RC522 (SPI) | `SS=5`, `RST=4`, `SCK=18`, `MOSI=23`, `MISO=19` | **Wajib `3.3V`** (jangan `5V`) |
| **Door (#1)** | Servo SG90 | `Signal=13` | Catu **`+5V` eksternal** + *common GND* |
| **Door (#1)** | Reed Switch MC-38 | `GPIO 26` – `GND` | Non-polar, `INPUT_PULLUP` |
| **Door (#1)** | Sensor Getar SW-420 | `DO=34` | Input-only, `3.3V` |
| **Door (#1)** | 3 LED Indikator | Hijau `25`, Kuning `27`, Merah `32` | Resistor seri `220–330 Ω` |
| **Hub (#2)** | OLED 0.96" SSD1306 | `SDA=21`, `SCL=22` | I2C `0x3C`, `3.3V` |
| **Hub (#2)** | Buzzer 2-Pin Active | `+` `GPIO 25`, `-` `GND` | `BUZZER_ACTIVE_LEVEL = HIGH` |
| **Hub (#2)** | 2 LED Indikator | Merah `26`, Hijau `27` | Resistor seri `220–330 Ω` |

### 5. Maket 3D Print (`hardware/`) & Alat Uji (`tests/`)
- **CAD & 3D Print ([hardware/cad/README.md](hardware/cad/README.md))**: 3 berkas `.stl` siap cetak (`01_Security_Hub_Box.stl`, `02_Door_Frame_and_Base.stl`, `03_Door_Leaf_and_Latch.stl`) beserta 5 gambar pratinjau/diagram rakitan (dimensi bed `<= 220 × 220 mm`).
- **Simulator & Latency Logger ([tests/README.md](tests/README.md))**: `tests/mqtt_simulator.py`, `tests/latency_logger.py`, `tests/mqtt_contract.py`, dan unit test `tests/test_simulator_and_logger.py`.

---

## Testing and Evaluation

### 1. Validasi Fungsional 6 Acceptance Criteria (Hardware Live)
Pengujian fungsional end-to-end telah dijalankan tim menggunakan `ESP32-CAM`, `esp32_door` (RC522, SG90, MC-38, SW-420), `esp32_hub` (OLED `0x3C`, buzzer 2-pin aktif, LED), broker MQTT lokal `:1883`, dan dashboard Blynk Cloud:

| Acceptance Criteria | Target Kontrak | Hasil Uji Fungsional | Catatan Pengukuran Formal |
| :--- | :--- | :---: | :--- |
| **AC #1 — Akurasi MFA** | `>= 90%` (min. 10 terdaftar + 10 asing, 30–60 cm) | **Berhasil** *(wajah & UID 1-to-1)* | Pengambilan statistik 20 sampel disiapkan via `vision_node` |
| **AC #2 — Brute Force Lockout** | `3×` gagal → `LOCKOUT` `30 ± 0,5 s` | **Berhasil** *(fungsional)* | Logger CSV presisi tersedia di `tests/latency_logger.py` |
| **AC #3 — Auto-Lock** | Terkunci ulang `10 ± 0,5 s` setelah akses sah | **Berhasil** *(fungsional)* | Logger CSV presisi tersedia di `tests/latency_logger.py` |
| **AC #4 — Latensi Deteksi Intrusi** | Buzzer & OLED aktif `< 2 s` saat `FORCED_ENTRY` / `VIBRATION` | **Berhasil** *(fungsional)* | Logger CSV presisi tersedia di `tests/latency_logger.py` |
| **AC #5 — Deteksi Sabotase** | `SABOTAGE!` dalam `6–8 s` (watchdog `7 s`) | **Berhasil** *(fungsional)* | Logger CSV presisi tersedia di `tests/latency_logger.py` |
| **AC #6 — Remote Command Blynk** | `ARM` / `DISARM` / `RESET_ALARM` `< 2 s` | **Berhasil** *(sinkron dua arah)* | Logger CSV presisi tersedia di `tests/latency_logger.py` |

### 2. Pengujian Otomatis Kontrak MQTT & Latency Logger
Unit test Python pada `tests/test_simulator_and_logger.py` memastikan kepatuhan kontrak 5 topik, aturan `retain`, parser CLI simulator, pelacakan AC #2–#6, dan ekspor CSV:

```text
python -m unittest discover -s tests -p "test_*.py" -v
Ran 7 tests in 0.016s — OK
```

### 3. Evaluasi & Catatan Teknis
- Pemisahan catu daya `+5V` eksternal untuk Servo SG90 dengan *common GND* efektif mencegah *brownout*/reset palsu pada ESP32S #1 saat palang bergerak.
- Penggunaan `TaskMQTT` tunggal + `MqttOutQueue` menghilangkan potensi *race condition* pada library `PubSubClient` yang tidak *thread-safe*.
- Kalibrasi sekrup potensiometer pada modul SW-420 penting agar getaran mekanik servo/meja tidak memicu alarm getar berlebih.
- Dokumentasi foto rangkaian fisik asli, skematik final di `hardware/`, dan laporan akhir `.pdf` dilengkapi secara terpisah untuk pengumpulan mata kuliah.

---

## Conclusion

Sistem **Multi-Factor Smart Access & Distributed Intrusion Detection System** telah berhasil diimplementasikan secara terdistribusi menggunakan 1 Laptop (`vision_node` + broker MQTT lokal) dan 2 NodeMCU ESP32S (`esp32_door` dan `esp32_hub`) dengan integrasi Blynk Cloud. Seluruh mekanisme utama — autentikasi ganda 1-to-1 (wajah + RFID), penguncian otomatis servo, penegakan pintu wajib tertutup, proteksi *brute force*, deteksi intrusi Reed/SW-420, serta deteksi sabotase daya berbasis watchdog `7000 ms` — berjalan selaras dalam arsitektur FreeRTOS yang modular dan telah teruji secara fungsional serta tervalidasi kontrak MQTT-nya melalui `7/7` unit test.

**Rencana Pengembangan Lanjutan:**
1. **Liveness Detection (Anti-Spoofing)**: Menambahkan deteksi kedipan mata / gerakan kepala pada `vision_node/` untuk menangkal pemalsuan foto dari layar ponsel.
2. **Backup Power (UPS) & Local Logging**: Baterai cadangan pada Security Hub dan pencatatan log akses lokal (SD Card/EEPROM) saat jaringan padam.
3. **Emergency Lockdown Mode**: Tombol khusus Blynk untuk membekukan seluruh akses instan apabila kartu RFID hilang.
4. **Ekspansi Multi-Zone & Enkripsi TLS**: Dukungan banyak node pintu dalam satu Hub serta pengamanan MQTT TLS dan PCB kustom.

---

## References

[1] Kelompok 7 DTE FTUI, "Arsitektur Sistem & Kontrak Terkunci: Multi-Factor Smart Access & Distributed Intrusion Detection System," `docs/architecture.md`, 2026.

[2] Espressif Systems, "ESP32 Series Datasheet & ESP-IDF FreeRTOS Documentation," [Online]. Available: https://docs.espressif.com/projects/esp-idf/en/latest/esp32/api-reference/system/freertos.html

[3] OpenCV Zoo, "Face Detection YuNet (`face_detection_yunet_2023mar.onnx`) and Face Recognition SFace (`face_recognition_sface_2021dec.onnx`)," [Online]. Available: https://github.com/opencv/opencv_zoo

[4] OASIS Standard, "MQTT Version 3.1.1 Specification," and Eclipse Foundation, "Eclipse Mosquitto & Eclipse Paho MQTT Python Client (`paho-mqtt >= 2.0.0`)," [Online]. Available: https://mosquitto.org/

[5] N. O'Leary, "PubSubClient (`@ ^2.8`)," B. Blanchon, "ArduinoJson (`@ ^7.0.4`)," K. Harrington, "ESP32Servo (`@ ^3.0.5`)," G. Balboa, "MFRC522 (`@ ^1.4.11`)," Blynk, "Blynk (`@ ^1.3.2`)," and Adafruit, "Adafruit SSD1306 (`@ ^2.5.13`) & Adafruit GFX Library (`@ ^1.11.11`)," `platformio.ini`, 2026.
