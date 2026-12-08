# Architecture & Technical Specification: Multi-Factor Smart Access & Distributed Intrusion Detection System

> **Single Source of Truth** — Spesifikasi teknis final untuk pengembangan paralel 4 modul (`vision_node`, `esp32_door`, `esp32_hub`, dan `hardware/tests`).
>
> **Aturan Kerja Paralel (Mengikat Seluruh Modul):**
> 1. **DILARANG mengubah sepihak** kontrak pada dokumen ini: 5 topik MQTT, struktur key JSON, string enum, format `user` & `RFID UID`, pinout GPIO, Virtual Pin & Event Blynk, parameter timer, versi library `platformio.ini`, maupun struktur folder.
> 2. **Konstanta kalibrasi lokal** (`REED_OPEN_STATE`, `BUZZER_ACTIVE_LEVEL`, `SERVO_LOCK_ANGLE`, `SERVO_UNLOCK_ANGLE`, `SFACE_COSINE_THRESHOLD`) hanya diubah di `include/config.h` atau `vision_node/config.py`.
> 3. **Kredensial sensitif** (SSID/password WiFi, IP broker, token Blynk) wajib ditempatkan di `include/secrets.h` (di-`.gitignore`) dan `vision_node/.env` / config lokal yang di-`.gitignore`, bukan di-hardcode pada file yang di-commit.

---

## 1. Masalah Aktual, Solusi, & Arsitektur Sistem

### Masalah Aktual & Nilai Guna
Ruang laboratorium, ruang server, atau ruang penyimpanan perangkat elektronik sering hanya mengandalkan kunci fisik atau satu faktor autentikasi yang mudah diduplikasi atau dipinjamkan, serta tidak memiliki deteksi pembobolan maupun pemutusan daya perangkat secara *real-time*. Sistem ini menggabungkan **autentikasi multi-faktor ketat (Pengenalan Wajah + RFID RC522 berpasangan 1-to-1)** pada unit pintu dengan **deteksi intrusi dan sabotase terdistribusi** pada unit pos jaga terpisah yang memicu alarm lokal serta notifikasi dan kontrol jarak jauh via Blynk Cloud.

### Topologi Sistem (1 Laptop + 2 NodeMCU ESP32S + Opsional ESP32-CAM)
Pemisahan fisik antara **Unit Pintu** (lapangan) dan **Security Hub** (ruang admin / pos jaga) membuat pemutusan daya atau pencabutan kabel unit pintu tetap terdeteksi sebagai sabotase oleh unit pusat.

```text
+-------------------------------------------------------------------+
| Laptop: Python Vision Node (Multi-ImageSource, YuNet+SFace,       |
|         Async ImageKit Uploader) + Mosquitto Broker (Port 1883)   |
| (Hotspot HP Pribadi 2.4 GHz + Internet Aktif)                     |
+-------------+------------------------------------+----------------+
              | MQTT:                              | HTTPS (Async, Event-Only):
              | - TX: security/vision/result       | 1) Upload annotated JPEG -> ImageKit Cloud
              | - RX: security/door/alert          | 2) Auto-cleanup expired images (retention)
              v                                    | 3) Update Image URL -> Blynk Cloud (V5)
+----------------------------------+               v
| ESP32S #1: Door & Perimeter Unit |         +------------------------+
| (RFID RC522, Servo SG90, MC-38,  |         | ImageKit Cloud CDN     |
|  SW-420, 3 LED)                  |         | (/smart-access/events) |
+----------------+-----------------+         +-----------+------------+
                 ^                                       | URL via Blynk REST API
                 | MQTT Dua Arah (Mosquitto Port 1883)   | (langsung dari vision_node)
                 | - #1 -> #2: status, alert, heartbeat  v
                 | - #2 -> #1: command (ARM/DISARM/     +------------------------+
                 |             RESET_ALARM)             | Blynk Cloud            |
                 v                                      | (V0-V4 Hub, V5 Image,  |
+--------------------------------------------------+    |  Event security_alert) |
| ESP32S #2: Security Hub & Blynk                  +--->+------------------------+
| (OLED SSD1306, Buzzer 3-pin, LED, Blynk V0-V4)   |
+--------------------------------------------------+
```

### Infrastruktur Jaringan & Mosquitto Windows (Wajib)
- **Hotspot HP Pribadi `2.4 GHz` + Internet Aktif**: Hubungkan Laptop dan kedua ESP32S (serta ESP32-CAM bila dipakai) ke satu **hotspot HP mode `2.4 GHz`** *(wajib `2.4 GHz` karena chip WiFi ESP32 tidak mendukung `5 GHz`)*. Internet dibutuhkan ESP32S #2 untuk terhubung ke **Blynk Cloud**, sementara jaringan lokal hotspot dipakai untuk komunikasi MQTT ke Mosquitto Broker di Laptop agar terbebas dari blokir port `1883` jaringan publik yang memblokir port tersebut dan berlatensi rendah.
- **Konfigurasi Mosquitto v2.0+ di Laptop Windows**:
  1. Tambahkan dua baris berikut pada `mosquitto.conf` *(default Mosquitto v2+ hanya mendengarkan `127.0.0.1`)*:
     ```text
     listener 1883 0.0.0.0
     allow_anonymous true
     ```
  2. Buka aturan *inbound* **TCP port `1883`** pada Windows Defender Firewall (profil jaringan Private / hotspot).
  3. Jalankan Mosquitto dengan file config tersebut (`mosquitto -c <path>\mosquitto.conf -v`) dan periksa IPv4 Laptop via `ipconfig` untuk diisikan ke `include/secrets.h` serta konfigurasi `vision_node/`.

### Peran Tiap Device
1. **Laptop (`vision_node/` + Mosquitto Broker)**: Menjalankan Mosquitto Broker lokal (`1883`) dan pipeline Python Face Recognition multi-wajah & multi-kamera (OpenCV YuNet + SFace) melalui abstraksi `ImageSource` (Webcam Laptop, ESP32-CAM MJPEG stream, ESP32-CAM HTTP JPEG snapshot, HTTP Push server, maupun file/folder uji lokal). Mem-publish hasil pengenalan wajah per `(source, user)` ke `security/vision/result`, memantau `security/door/alert`, mengunggah snapshot beranotasi berbasis event (`first_seen`, `movement`, `alert`) secara asinkron ke **ImageKit Cloud** (lengkap dengan pembersihan otomatis gambar lama), dan memperbarui URL gambar terbaru ke **Blynk Cloud (`V5`)** langsung melalui **Blynk HTTPS REST API**.
2. **ESP32S #1 (`src/esp32_door/`) — Door & Perimeter Unit**: Mengevaluasi MFA *Strict 1-to-1* (wajah + kartu RFID RC522), mengontrol Servo SG90, memantau Reed Switch MC-38 dan sensor getaran SW-420 lewat GPIO interrupt + FreeRTOS Binary Semaphore, mengendalikan 3 LED indikator pintu, dan mengirim heartbeat tiap `2 detik`.
3. **ESP32S #2 (`src/esp32_hub/`) — Security Hub & Blynk**: Memantau status, alert, dan heartbeat ESP32S #1 menggunakan `HeartbeatWatchdogTimer` (`7 detik`), menampilkan state di OLED 0.96" I2C SSD1306, membunyikan Modul Buzzer Aktif 3-pin + LED Darurat + LED Status Hijau dengan pola berbeda, dan mengelola kontrol serta notifikasi (`V0`–`V4` & event `security_alert`) di Blynk Cloud secara *non-blocking* (`Blynk.config()`).

---

## 2. Kontrak Komunikasi MQTT & Format Data (DIKUNCI)

Seluruh komunikasi menggunakan **QoS 0** (`PubSubClient` pada ESP32 hanya mendukung QoS 0 untuk `publish()`).

### Skema 5 Topik MQTT
| Topik | Arah | `retain` | Payload JSON Final | Catatan |
| :--- | :--- | :---: | :--- | :--- |
| `security/vision/result` | Laptop → ESP32 #1 | **`false`** | `{"face_valid":true,"user":"andi","score":0.62,"source":"cam_1"}` | Publish per `(source, user)` tiap 5 frame berturut-turut + cooldown `3000 ms`; field `"source"` opsional & *backward-compatible* dengan ESP32 #1 |
| `security/door/status` | ESP32 #1 → ESP32 #2 | **`true`** | `{"state":"ARMED","user":"none","door_open":false}` | Sinkronisasi state; boleh di-retain agar Hub langsung sinkron |
| `security/door/alert` | ESP32 #1 → ESP32 #2 & Laptop | **`false`** | `{"type":"FORCED_ENTRY","detail":"reed_opened"}` | Alert prioritas tinggi (3 tipe enum resmi); juga memicu upload snapshot beranotasi ke ImageKit di Laptop |
| `security/door/heartbeat` | ESP32 #1 → ESP32 #2 | **`false`** | `{"uptime":120,"state":"ARMED"}` | Sinyal hidup berkala setiap `2000 ms` |
| `security/hub/command` | ESP32 #2 → ESP32 #1 | **`false`** | `{"cmd":"ARM"}` | Perintah jarak jauh dari Blynk ke Unit Pintu |

> **Aturan Wajib `retain`**: Hanya `security/door/status` yang menggunakan `retain = true`. Empat topik lainnya **wajib `retain = false`** agar alarm, deteksi wajah, atau perintah remote lama tidak terpicu ulang ketika perangkat reconnect.

### Enum & Format String Resmi (*Case-Sensitive*)
- **`state` pada `security/door/status` & `heartbeat`**: `"ARMED"`, `"DISARMED"`, `"UNLOCKED"`, `"LOCKOUT"`, `"ALARM"`. *(State lokal tambahan di OLED/Blynk Hub ESP32 #2: `"SABOTAGE!"` dan `"NET_LOST"`).*
- **`type` & `detail` pada `security/door/alert`** *(hanya 3 tipe resmi tanpa sensor gerak PIR)*:
  - `"FORCED_ENTRY"` → `"detail": "reed_opened"`
  - `"VIBRATION"` → `"detail": "vibration_detected"`
  - `"BRUTE_FORCE"` → `"detail": "invalid_attempts_3x"`
- **`cmd` pada `security/hub/command`**: `"ARM"`, `"DISARM"`, `"RESET_ALARM"`.
- **Format `user`**: String **lowercase ASCII tanpa spasi** sesuai nama sub-folder dataset (contoh: `"andi"`, `"budi"`, `"unknown"` ketika `face_valid: false`, dan `"none"` ketika tidak ada user aktif).
- **Format `RFID UID`**: String **uppercase hex 2 digit per byte tanpa spasi atau pemisah** (contoh: `"A1B2C3D4"` untuk UID 4-byte atau `"04A1B2C3D4E5F6"` untuk UID 7-byte, nol di depan wajib dipertahankan). Konversi wajib di ESP32 #1:
  ```cpp
  String formatUidHex(const MFRC522::Uid& uid) {
    String out;
    out.reserve(uid.size * 2);
    for (byte i = 0; i < uid.size; i++) {
      if (uid.uidByte[i] < 0x10) out += '0';
      out += String(uid.uidByte[i], HEX);
    }
    out.toUpperCase();
    return out;
  }
  ```

### Kontrak Header Bersama (`include/mqtt_contract.h`) & Template Rahasia (`include/secrets.example.h`)
Seluruh firmware ESP32 #1 dan #2 wajib memakai konstanta dari `include/mqtt_contract.h`:

```cpp
#pragma once

// Topik MQTT Resmi
static constexpr const char* TOPIC_VISION_RESULT  = "security/vision/result";
static constexpr const char* TOPIC_DOOR_STATUS    = "security/door/status";
static constexpr const char* TOPIC_DOOR_ALERT     = "security/door/alert";
static constexpr const char* TOPIC_DOOR_HEARTBEAT = "security/door/heartbeat";
static constexpr const char* TOPIC_HUB_COMMAND    = "security/hub/command";

// Enum State (ESP32 #1 & Hub)
static constexpr const char* STATE_ARMED    = "ARMED";
static constexpr const char* STATE_DISARMED = "DISARMED";
static constexpr const char* STATE_UNLOCKED = "UNLOCKED";
static constexpr const char* STATE_LOCKOUT  = "LOCKOUT";
static constexpr const char* STATE_ALARM    = "ALARM";
static constexpr const char* HUB_STATE_SABOTAGE = "SABOTAGE!";
static constexpr const char* HUB_STATE_NET_LOST = "NET_LOST";

// Enum Alert
static constexpr const char* ALERT_FORCED_ENTRY = "FORCED_ENTRY";
static constexpr const char* ALERT_VIBRATION    = "VIBRATION";
static constexpr const char* ALERT_BRUTE_FORCE  = "BRUTE_FORCE";

// Enum Command
static constexpr const char* CMD_ARM         = "ARM";
static constexpr const char* CMD_DISARM      = "DISARM";
static constexpr const char* CMD_RESET_ALARM = "RESET_ALARM";

// Parameter Waktu & Ambang Terkunci (ms)
static constexpr uint32_t FACE_WINDOW_MS         = 15000;
static constexpr uint32_t AUTO_LOCK_MS           = 10000;
static constexpr uint32_t SERVO_GRACE_MS         = 2000;
static constexpr uint32_t STARTUP_GRACE_MS       = 2000;
static constexpr uint32_t DOOR_CLOSE_SETTLE_MS   = 1000;
static constexpr uint32_t LOCKOUT_MS             = 30000;
static constexpr uint32_t HEARTBEAT_INTERVAL_MS  = 2000;
static constexpr uint32_t HEARTBEAT_WATCHDOG_MS  = 7000;
static constexpr uint32_t DEBOUNCE_SW420_MS      = 500;
static constexpr uint32_t DEBOUNCE_REED_MS       = 200;
static constexpr uint32_t BLYNK_ALERT_COOLDOWN_MS = 15000;
static constexpr uint8_t  MAX_AUTH_FAILS         = 3;
```

Template `include/secrets.example.h` (di-commit ke repo; tiap anggota menyalin menjadi `include/secrets.h` yang ada di `.gitignore`):

```cpp
#pragma once

#define WIFI_SSID           "NAMA_HOTSPOT_24GHZ"
#define WIFI_PASS           "PASSWORD_HOTSPOT"
#define MQTT_BROKER_IP      "192.168.43.100"
#define MQTT_BROKER_PORT    1883

#define BLYNK_TEMPLATE_ID   "TMPLxxxxxxxxx"
#define BLYNK_TEMPLATE_NAME "Smart Security Hub"
#define BLYNK_AUTH_TOKEN    "ISI_AUTH_TOKEN_BLYNK"
```

---

## 3. State Machine (FSM), Logika MFA, Parameter Waktu, & Indikator Lokal (DIKUNCI)

### Tabel Parameter Waktu & Debounce Terkunci
| Parameter | Nilai Final | Referensi Acceptance Criteria |
| :--- | :---: | :--- |
| `FACE_WINDOW_MS` (`FaceWindowTimer`) | **15.000 ms (15 detik)** | AC #1 — jendela menunggu tap RFID |
| `AUTO_LOCK_MS` (`AutoLockTimer`) | **10.000 ms (10 detik)** | AC #3 — target `10 ± 0,5 detik` |
| `SERVO_GRACE_MS` | **2.000 ms (2 detik)** | Jeda pasca servo mengunci sebelum ISR SW-420 aktif |
| `STARTUP_GRACE_MS` | **2.000 ms (2 detik)** | Jeda saat ESP32 #1 baru boot sebelum ISR aktif |
| `DOOR_CLOSE_SETTLE_MS` | **1.000 ms (1 detik)** | Jeda setelah pintu ditutup (dari status tunggu tutup) sebelum servo kunci |
| `LOCKOUT_MS` (`LockoutTimer`) | **30.000 ms (30 detik)** | AC #2 — target `30 ± 0,5 detik` |
| `HEARTBEAT_INTERVAL_MS` | **2.000 ms (2 detik)** | Interval publish `security/door/heartbeat` |
| `HEARTBEAT_WATCHDOG_MS` | **7.000 ms (7 detik)** | AC #5 — target `6–8 detik` |
| `DEBOUNCE_SW420_MS` / `DEBOUNCE_REED_MS` | **500 ms** / **200 ms** | Peredam *chattering* dan *switch bounce* |
| Vision konfirmasi / cooldown | **5 frame** / **3.000 ms** | Stabilitas deteksi tanpa membanjiri broker |
| `BLYNK_ALERT_COOLDOWN_MS` | **15.000 ms (15 detik)** | Cooldown notifikasi per tipe alert di Blynk |

### Logika Autentikasi MFA (*Strict 1-to-1 Pairing*)
- ESP32 #1 menyimpan tabel pasangan resmi di `include/config.h`:
  `struct AuthorizedUser { const char* uid; const char* user; };`
- **Saat menerima `security/vision/result`**:
  - Jika `face_valid == true` dan state bukan `LOCKOUT` / `ALARM`: set `faceValidActive = true`, simpan `pendingFaceUser = user`, nyalakan LED Kuning, dan jalankan/reset `FaceWindowTimer` (`15 detik`).
  - Jika `face_valid == false`: kosongkan `faceValidActive = false`, matikan LED Kuning, tampilkan `UNKNOWN` di Serial/log. **Jangan menambah `fail_count`** *(agar frame rate kamera tidak memicu lockout otomatis)*.
- **Saat kartu RFID di-tap (`TaskAccessInput`)**:
  - Bila state sedang **`LOCKOUT`** atau **`ALARM`**: **abaikan semua input akses** (jangan buka kunci, jangan reset `LockoutTimer`).
  - Bila `faceValidActive == true` **DAN** UID kartu terdaftar **DAN** `user` milik UID sama dengan `pendingFaceUser`:
    - Reset `fail_count = 0`, bersihkan `faceValidActive = false`, hentikan `FaceWindowTimer`.
    - Kirim perintah buka servo ke `DoorCmdQueue`, ubah state ke `UNLOCKED`, publish `door/status`, dan mulai `AutoLockTimer` (`10 detik`).
  - Selain syarat di atas (kartu ilegal, kartu milik orang lain, atau tap saat `faceValidActive == false`):
    - Tambah `fail_count++`.
    - Jika `fail_count >= 3`: reset `fail_count = 0`, bersihkan `faceValidActive = false`, masuk ke state **`LOCKOUT`**, jalankan `LockoutTimer` (`30 detik`), publish `door/status` (`LOCKOUT`), dan publish `door/alert` (`type: "BRUTE_FORCE"`, `detail: "invalid_attempts_3x"`).

### Aturan Transisi FSM ESP32 #1
1. **Default Boot**: Saat dinyalakan, ESP32 #1 langsung masuk ke state **`ARMED`** dengan servo di posisi kunci (`SERVO_LOCK_ANGLE`) dan menjalankan `STARTUP_GRACE_MS` (`2 detik`) sebelum evaluasi intrusi diaktifkan.
2. **Edge Case `DISARM` saat `UNLOCKED`**: Jika admin mengirim perintah `DISARM` sementara pintu sedang `UNLOCKED`, sistem langsung pindah ke `DISARMED`, menghentikan `AutoLockTimer`, dan **mengabaikan penguncian otomatis** saat timer semula berakhir.
3. **Edge Case Pintu Masih Terbuka (`door_open == true`)**: Jika `AutoLockTimer` berakhir atau perintah `ARM` masuk ketika Reed Switch masih terbuka (`door_open == true`), ESP32 #1 **menahan penguncian servo** (aktifkan flag `pendingRelock = true`, cetak `"CLOSE_DOOR"` di Serial, dan publish `door/status` dengan `"door_open": true`). Begitu Reed Switch mendeteksi pintu ditutup (`door_open == false`) → tunggu `1 detik` (`DOOR_CLOSE_SETTLE_MS`) → gerakkan servo ke `SERVO_LOCK_ANGLE` → tunggu `2 detik` (`SERVO_GRACE_MS`) → aktifkan kembali interrupt perimeter → masuk state **`ARMED`**.
4. **Intrusi Fisik (`ARMED` → `ALARM`)**: Hanya diproses ketika `state == ARMED` di luar *grace period*. Pembukaan Reed Switch mengirim `FORCED_ENTRY`; getaran SW-420 mengirim `VIBRATION`; keduanya mengubah state ESP32 #1 ke **`ALARM`**.
5. **Perilaku Command Remote (`RESET_ALARM` vs `DISARM` vs `ARM`)**:
   - `RESET_ALARM`: Meredam `ALARM` (dan `SABOTAGE!` di Hub) lalu mengembalikan sistem ke `ARMED` (menunggu pintu tertutup terlebih dahulu bila `door_open == true`). **Tidak** membatalkan state `LOCKOUT` yang masih aktif.
   - `DISARM`: *Admin override* penuh — menghentikan `ALARM` maupun `SABOTAGE!`, membatalkan `LOCKOUT` aktif, mereset `fail_count = 0`, menonaktifkan deteksi intrusi, dan masuk ke `DISARMED`.
   - `ARM`: Memulihkan sistem ke `ARMED` (atau `pendingRelock` bila pintu terbuka). Diabaikan jika sedang `LOCKOUT`.

### Indikator 3 LED ESP32S #1 (Unit Pintu)
| Kondisi Sistem ESP32 #1 | LED Hijau (`GPIO 25`) | LED Kuning (`GPIO 27`) | LED Merah (`GPIO 32`) |
| :--- | :---: | :---: | :---: |
| `ARMED` (siaga normal) | `OFF` | `OFF` | `OFF` |
| `ARMED` + `Face Valid` aktif (15 dtk) | `OFF` | **`ON` solid** | `OFF` |
| `UNLOCKED` (akses MFA sah) | **`ON` solid** | `OFF` | `OFF` |
| `DISARMED` (mode non-aktif admin) | **Blink lambat (`1000 ms`)** | `OFF` | `OFF` |
| `LOCKOUT` (30 dtk) | `OFF` | `OFF` | **`ON` solid** |
| `ALARM` (intrusi fisik) | `OFF` | `OFF` | **Blink cepat (`200 ms`)** |

### Pola Buzzer, LED, & Layout OLED SSD1306 ESP32S #2 (Security Hub)
| State / Alert Hub | Buzzer Aktif 3-pin (`GPIO 25`) | LED Darurat Merah (`GPIO 26`) | LED Status Hijau (`GPIO 27`) |
| :--- | :--- | :--- | :--- |
| `ARMED` / `UNLOCKED` / `DISARMED` | Mati *(senyap)* | Mati | `ON` solid (`ARMED`/`UNLOCKED`) atau Blink lambat (`DISARMED`) |
| `BRUTE_FORCE` (`LOCKOUT`) | **3× beep pendek** (`150 ms ON / 150 ms OFF`), lalu diam | `ON` solid selama 30 detik | `ON` solid |
| `FORCED_ENTRY` / `VIBRATION` (`ALARM`) | **Beep cepat kontinu** (`200 ms ON / 200 ms OFF`) | **Blink cepat** (`200 ms`) | `ON` solid |
| `SABOTAGE!` *(syarat: `mqttClient.connected() == true`)* | **Beep panjang berulang** (`700 ms ON / 300 ms OFF`) | **Blink lambat** (`500 ms`) | `ON` solid |
| `NET_LOST` *(koneksi MQTT Hub terputus)* | Mati *(senyap)* | Mati | **Blink cepat** (`200 ms`) |

- **Layout Standar OLED SSD1306 128×64 (`TaskDisplay` + `DisplayMutex`)**:
  - **Baris 1 (kecil, y=0)**: `HUB [MQTT OK]` atau `HUB [NET_LOST]`
  - **Baris 2 (besar `setTextSize(2)`, y=16)**: State aktif (`ARMED`, `UNLOCKED`, `LOCKOUT`, `ALARM!`, `SABOTAGE!`, `DISARMED`, atau `NET_LOST`)
  - **Baris 3 (kecil, y=40)**: Event terakhir (`EVT: UNLOCK andi`, `EVT: FORCED_ENTRY`, `EVT: CLOSE DOOR`)
  - **Baris 4 (kecil, y=54)**: Status node pintu (`DOOR:ON | CLOSED` atau `DOOR:OFF | OPEN`)

---

## 4. Desain FreeRTOS, Blynk Cloud, & Vision Node (DIKUNCI)

### Guardrails Wajib Firmware ESP32
1. **Isolasi `PubSubClient`**: `PubSubClient` **tidak *thread-safe***. Seluruh `mqttClient.loop()`, logika reconnect, dan `mqttClient.publish()` wajib hanya dipanggil dari dalam `TaskMQTT` melalui **`MqttOutQueue`**.
2. **Gunakan ArduinoJson v7**: Wajib memakai API `JsonDocument doc;`, `deserializeJson(doc, payload);`, dan `serializeJson(doc, outBuf);` *(jangan memakai `StaticJsonDocument` v6)*.
3. **ISR 2 Sensor di `TaskPerimeterRead` (ESP32 #1)**: Reed Switch (`GPIO 26`) dan SW-420 (`GPIO 34`) menggunakan `attachInterrupt()` dengan 1 **Binary Semaphore (`IntrusionSem`)** via `xSemaphoreGiveFromISR()` ditambah 2 flag `volatile bool isrReedTriggered = false;` dan `volatile bool isrVibTriggered = false;` serta pemeriksaan debounce di dalam task agar `FORCED_ENTRY` dan `VIBRATION` tetap dibedakan dengan pasti.
4. **Thread-Safety State & OLED**: Gunakan `StateMutex` untuk melindungi pembacaan/penulisan state sistem di ESP32 #1, dan `DisplayMutex` untuk melindungi bus I2C serta buffer layar OLED SSD1306 di ESP32 #2.

### Arsitektur Task, Prioritas, & Stack Size
#### ESP32S #1 — Door & Perimeter Unit
| Task / Timer | Prioritas | Stack (Bytes) | IPC / Fungsi |
| :--- | :---: | :---: | :--- |
| `TaskPerimeterRead` | **`4`** *(Tertinggi)* | `4096` | Menunggu `IntrusionSem` dari ISR Reed Switch & SW-420 saat `ARMED`; dorong alert ke `MqttOutQueue` |
| `TaskDoorControl` | **`3`** | `3072` | Membaca `DoorCmdQueue` untuk menggerakkan Servo SG90 (`LOCK`/`UNLOCK`) |
| `TaskAccessInput` | **`3`** | `4096` | Polling RFID RC522, validasi Strict 1-to-1 MFA (`StateMutex`), update `fail_count`, kendali 3 LED |
| `TaskMQTT` | **`2`** | `8192` | Koneksi WiFi & Mosquitto, baca `MqttOutQueue` untuk publish, terima `vision/result` & `hub/command` |
| `TaskHeartbeat` | **`1`** | `3072` | Dorong JSON heartbeat setiap `2000 ms` ke `MqttOutQueue` |
| *Software Timers* | — | — | `FaceWindowTimer` (`15 s`), `AutoLockTimer` (`10 s`), `LockoutTimer` (`30 s`) |

#### ESP32S #2 — Security Hub & Blynk
| Task / Timer | Prioritas | Stack (Bytes) | IPC / Fungsi |
| :--- | :---: | :---: | :--- |
| `TaskAlarmManager` | **`4`** *(Tertinggi)* | `3072` | Membaca `AlarmEventQueue` / state alarm untuk pola Buzzer 3-pin & LED |
| `TaskMQTT` | **`3`** | `8192` | Koneksi WiFi & Mosquitto, reset `HeartbeatWatchdogTimer` tiap heartbeat masuk, publish `hub/command` |
| `TaskDisplay` | **`2`** | `4096` | Render 4 baris OLED SSD1306 menggunakan `DisplayMutex` |
| `TaskBlynk` | **`1`** *(Terendah)* | `8192` | `Blynk.config()` + `Blynk.run()` non-blocking, kirim push event ber-*cooldown* `15 s`, baca `V0`/`V1` |
| *Software Timer* | — | — | `HeartbeatWatchdogTimer` (`7000 ms`): memicu `SABOTAGE!` **hanya jika** `mqttClient.connected() == true`; jika broker Hub sendiri putus → tampilkan `NET_LOST` |

### Kontrak Datastream, Event, & Sinkronisasi Blynk Cloud (ESP32 #2)
| Virtual Pin | Tipe Data | Widget Dashboard | Fungsi & Aturan |
| :---: | :---: | :--- | :--- |
| **`V0`** | Integer (`0`/`1`) | Switch | Kontrol **Arm / Disarm** (`1` → publish `ARM`, `0` → publish `DISARM`) |
| **`V1`** | Integer (`0`/`1`) | Push Button | Tombol **Reset Alarm** (eksekusi publish `RESET_ALARM` hanya saat `param.asInt() == 1`) |
| **`V2`** | String | Label / Value Display | **System State** (`ARMED`, `DISARMED`, `UNLOCKED`, `LOCKOUT`, `ALARM`, `SABOTAGE!`, `NET_LOST`) |
| **`V3`** | String | Label / Value Display | **Last Event** (contoh: `UNLOCKED: andi`, `FORCED_ENTRY`, `SABOTAGE!`) |
| **`V4`** | Integer (`0`/`1`) | LED Widget | **Door Unit Online** (`1` = heartbeat aktif, `0` = watchdog timeout / `SABOTAGE!`) |
| **`V5`** | Integer (`1`) + Property `urls` | Image Gallery Widget | **Latest Event Snapshot (ImageKit)** — menampilkan foto kamera beranotasi terbaru dari URL publik ImageKit (`https://ik.imagekit.io/...`) |

- **Event Push Notification**: Buat **1 Event Code** bernama **`security_alert`** di Blynk Console dan panggil `Blynk.logEvent("security_alert", msg)` dengan *cooldown* **`15 detik` per tipe alert** agar kuota *Events* Blynk Free Tier tidak cepat habis.
- **Integrasi ImageKit ↔ Blynk (`V5` Image Gallery — Jalur Final: Langsung dari `vision_node/` via Blynk HTTPS REST API)**:
  - Setiap kali `vision_node/imagekit_uploader.py` selesai mengunggah snapshot event beranotasi (`first_seen`, `movement`, atau `alert` dari `security/door/alert`), ImageKit mengembalikan URL publik CDN (`UploadResult.url`).
  - URL gambar terbaru tersebut diteruskan **langsung dari `vision_node/` ke Blynk Cloud** di dalam callback `on_result` uploader menggunakan **Blynk HTTPS REST API** (dengan `BLYNK_AUTH_TOKEN` di `vision_node/.env` yang di-`.gitignore`):
    1. `GET https://blynk.cloud/external/api/update/property?token=<BLYNK_AUTH_TOKEN>&pin=v5&urls=<imagekit_url>`
    2. `GET https://blynk.cloud/external/api/update?token=<BLYNK_AUTH_TOKEN>&v5=1`
  - **Alasan arsitektur terkunci**: jalur langsung menjaga kontrak tetap 5 topik MQTT, mencegah beban RAM/buffer `PubSubClient` di ESP32 #2 untuk URL panjang, dan memastikan bukti foto tetap masuk ke Blynk meskipun ESP32 #2 sedang *reboot* atau *reconnect*. Firmware `esp32_hub` **tidak** memproses `V5` (hanya menyediakan Datastream & Widget `V5` pada Template Blynk Cloud).
  - Karena pembersihan retensi ImageKit (`IMAGEKIT_RETENTION_HOURS`, default `24 jam`) menghapus gambar lama secara berkala, widget `V5` selalu diarahkan ke URL snapshot event terbaru yang masih aktif di CDN.
- **Aturan Koneksi & `BLYNK_CONNECTED()`**: Gunakan `WiFi.begin()` + `Blynk.config(BLYNK_AUTH_TOKEN)` + `Blynk.connect()` secara *non-blocking* (bukan `Blynk.begin()` yang memblokir boot saat internet lambat). Pada `BLYNK_CONNECTED()`, **DILARANG memanggil `Blynk.syncVirtual(V0)` atau `Blynk.syncVirtual(V1)`** — wajib lakukan `Blynk.virtualWrite()` mengirim state pintu aktual ke cloud agar nilai tombol lama di server tidak menimpa kondisi fisik pintu.

### Spesifikasi Teknis Vision Node (`vision_node/`)
- **Runtime & Dependensi Python**: Gunakan **Python 3.11 atau 3.12** *(gunakan venv Python 3.11/3.12 apabila wheel `opencv-python` belum tersedia di Python 3.14)*. Paket wajib: `opencv-python>=4.8.0`, `paho-mqtt>=2.0.0`, `numpy`.
- **API MQTT Python**: Wajib memakai `paho-mqtt` v2: `mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)`.
- **Model Face Recognition**: **OpenCV YuNet** (`face_detection_yunet_2023mar.onnx`) + **OpenCV SFace** (`face_recognition_sface_2021dec.onnx`), keduanya tersedia di OpenCV Zoo. Ambang cosine similarity default: **`SFACE_COSINE_THRESHOLD = 0.363`**.
- **Struktur Dataset**: Simpan di `vision_node/dataset/<username>/*.jpg` dengan `<username>` lowercase ASCII tanpa spasi dan **3–5 foto wajah jelas per user**. Hitung embedding semua foto saat startup dan simpan skor cosine terbaik per user.
- **Logika Konfirmasi Multi-Wajah, Multi-Kamera, & Anti-Flood**:
  - Setiap kamera (`source_id`) menjalankan pipeline konfirmasi independen: seluruh wajah pada frame diklasifikasikan sebagai `<username>` (bila `cosine_score >= 0.363`, `face_valid = true`) atau `"unknown"` (`face_valid = false`).
  - Jika ada wajah terdaftar (`face_valid = true`) pada frame, hasil `"unknown"` dari bystander ditekan agar tidak membatalkan jendela MFA user yang sah.
  - Hitung konsistensi label berturut-turut **per `(source_id, user)`**: setiap label yang terdeteksi **`5` frame berturut-turut** dan memenuhi cooldown per-label `>= 3000 ms` akan mem-publish pesan JSON mandiri ke `security/vision/result` (menyertakan `"source": "<source_id>"` secara *backward-compatible*), sehingga beberapa user atau beberapa kamera dapat menghasilkan beberapa hasil keamanan secara bersamaan. Jika tidak ada wajah terdeteksi di frame suatu kamera, reset seluruh counter kamera tersebut dan **jangan publish**.
- **Abstraksi Sumber Gambar & Multi-Kamera (`ImageSource` di `vision_node/image_source.py`)**:
  - Pipeline deteksi & pengenalan wajah menerima frame BGR dari satu atau beberapa `ImageSource` secara konkuren (reader thread terpisah per kamera + tampilan preview grid otomatis bila `>= 2` kamera). Konfigurasi via `IMAGE_SOURCES` (dipisah koma, mendukung penamaan opsional `nama=spec`, kompatibel mundur dengan `IMAGE_SOURCE` / `VIDEO_SOURCE`) di `vision_node/config.py`, `vision_node/.env`, atau argumen `--source` berulang:
    - **Webcam Laptop** (`0` atau `webcam:0`): fase development & uji mandiri, sekaligus target *fallback* otomatis pada mode 1 kamera.
    - **ESP32-CAM MJPEG Stream** (`http://<ip-esp32cam>:81/stream` atau `mjpeg:http://...`): pembaca stream MJPEG latar belakang yang selalu menyimpan frame JPEG terbaru (*latest-frame*) agar latensi rendah.
    - **ESP32-CAM HTTP JPEG Snapshot** (`http://<ip-esp32cam>/capture` atau `snapshot:http://...`): polling JPEG berkala untuk mode ESP32-CAM hemat daya / tanpa stream kontinu.
    - **HTTP Push Endpoint di Laptop** (`http-push://0.0.0.0:8080/frame` atau `push:8080`): ESP32-CAM dapat melakukan `HTTP POST` payload JPEG (`Content-Type: image/jpeg`) ke Laptop; endpoint `GET /health` tersedia untuk pengecekan koneksi.
    - **File / Folder Uji Lokal** (`file:<path>`): membaca 1 gambar, folder gambar, atau video lokal untuk uji *offline* & pengukuran akurasi AC #1.
    - **Contoh Multi-Kamera**: `IMAGE_SOURCES=front=http://192.168.43.120:81/stream,side=http://192.168.43.121/capture`.
  - Jangan menjalankan *face recognition* onboard di ESP32-CAM; seluruh inferensi YuNet + SFace tetap berjalan di Laptop.
- **Upload Gambar Event Beranotasi ke ImageKit (`vision_node/imagekit_uploader.py`, Opsional)**:
  - Ketika `IMAGEKIT_PRIVATE_KEY` diisi pada `vision_node/.env` (di-`.gitignore`), Vision Node secara asinkron (*non-blocking* worker queue) mengunggah snapshot beranotasi (bounding box, landmark, skor cosine, ID kamera, timestamp, & banner event) ke ImageKit Upload API (`POST https://upload.imagekit.io/api/v1/files/upload`).
  - Pemicu event dapat diatur via `IMAGEKIT_UPLOAD_ON` (`all`, `none`, atau kombinasi `valid,unknown,alert`): mencakup konfirmasi wajah terdaftar (`valid`), wajah tidak dikenal (`unknown`), serta alert intrusi/brute-force dari topik `security/door/alert` (`alert`).
  - **Penyaringan Event (`UploadEventGate`)**: Untuk menekan frekuensi upload, event wajah hanya diunggah saat orang **pertama kali terdeteksi** (`first_seen`, atau kembali setelah absen `>= IMAGEKIT_PRESENCE_TIMEOUT_SEC`, default `30 dtk`) atau saat terjadi **pergerakan signifikan** (`movement`, perpindahan posisi/skala wajah `>= IMAGEKIT_MOVEMENT_THRESHOLD` setelah jeda minimal `IMAGEKIT_MIN_UPLOAD_INTERVAL_SEC`, default `15 dtk`).
  - **Pembersihan Retensi Otomatis**: Worker secara berkala (`IMAGEKIT_CLEANUP_INTERVAL_MIN`, default `60 mnt`) menghapus gambar pada `IMAGEKIT_FOLDER` yang lebih tua dari `IMAGEKIT_RETENTION_HOURS` (default `24 jam`, set `0` untuk nonaktif) melalui ImageKit List & Batch Delete API.
  - **Kaitan dengan Blynk (`V5`)**: URL publik CDN (`UploadResult.url`) yang dikembalikan ImageKit siap digunakan untuk memperbarui widget **Image Gallery** pada Virtual Pin **`V5`** di Blynk Cloud (lihat Seksi *Integrasi ImageKit ↔ Blynk* di atas).
- **CLI Launcher & Utilitas Operasional (`vision_node/`)**:
  - `vision.ps1` (PowerShell) & `vision.bat` (CMD): CLI launcher yang otomatis mendeteksi/membuat `.venv` Python 3.12 dan mendukung menu interaktif (`launcher.py`) maupun subcommand langsung (`run`, `dry-run`, `headless`, `enroll`, `download`, `test`).
  - `download_models.py` (unduh ONNX YuNet & SFace dari OpenCV Zoo), `enroll.py` (rekam 3–5 foto wajah per user dengan deteksi YuNet), dan `test_vision_node.py` (unit & integration test offline penuh).

---

## 5. Hardware Final, BOM, Kelistrikan, Pinout, & Konstanta Kalibrasi

### A. Daftar Komponen Final (BOM)
| Device | Komponen Final (Qty) | Fungsi Utama |
| :--- | :--- | :--- |
| **Vision & Broker** | Laptop + Python + Mosquitto Broker (1) | Face Recognition YuNet+SFace & MQTT Broker lokal |
| | ESP32-CAM (1) *(+ opsional ESP32-CAM-MB)* | Opsional *IP Camera* MJPEG stream di maket (fallback Webcam Laptop) |
| **ESP32S #1 (Door)** | NodeMCU ESP32S (1) | Kontrol MFA, servo, sensor perimeter, & heartbeat |
| | **RFID RC522** + min. 3–5 kartu/tag (1 set + ekstra tag) | Faktor ke-2 MFA (2–4 kartu user valid + 1 kartu ilegal) |
| | **Servo SG90** (1) | Aktuator palang kunci pintu |
| | **Reed Switch MC-38** + magnet (1 set) | Sensor buka-tutup pintu (`FORCED_ENTRY`) |
| | **Sensor Getaran SW-420** (1) | Sensor getaran/dobrakan (`VIBRATION`) |
| | LED Hijau, Kuning, Merah (3) + Resistor 220Ω–330Ω | Indikator lokal MFA, state, & lockout |
| **ESP32S #2 (Hub)** | NodeMCU ESP32S (1) | Hub penerima status/alert/heartbeat & gateway Blynk |
| | **OLED 0.96" I2C SSD1306 4-pin** (1) | Display status lokal 3.3V (*fail-safe* saat internet lambat) |
| | **Modul Buzzer Aktif 3-pin** (`VCC`, `GND`, `I/O`) (1) | Alarm audio lokal (sudah ber-transistor driver di PCB) |
| | LED Darurat Merah (1) + LED Status Hijau (1) | Indikator darurat & koneksi Hub (`NET_LOST`) |
| **Pendukung & Maket** | 2× Breadboard, Kabel Jumper (M-M/M-F/F-F), Kabel Data USB | Perakitan breadboard terpisah #1 & #2 |
| | **Board Arduino (sumber 5V USB terpisah untuk Servo SG90)** (1) | Catu daya +5V eksternal terisolasi khusus Servo SG90 (via port USB 5V, wajib *common GND* ke ESP32 #1) |
| | **Maket 3D Print (filamen 3D print)** + aksesoris ringan (double tape foam / kabel ties / engsel cetak 3D) | Miniatur kusen & daun pintu + palang servo + dudukan sensor/Hub *(lihat spesifikasi mekanik di `hardware/README.md`)* |

### B. 4 Aturan Kelistrikan Kritis
1. **Catu Daya Servo SG90 Terpisah**: Servo **wajib** disuplai **+5V eksternal** (pin `5V` board Arduino terpisah yang dicolok ke sumber USB 5V — bukan barrel jack 9V/12V) dengan **wajib *common GND*** terhubung ke `GND` ESP32S #1. Pastikan palang 3D print ringan dan tidak *stall* agar arus tidak melewati batas polyfuse USB Arduino (~500 mA). Jangan ambil `VCC` servo dari pin `5V`/`3V3` ESP32 agar lonjakan arus tidak memicu *brownout/reboot* dan `SABOTAGE!` palsu.
2. **Tegangan RFID RC522**: Modul RC522 wajib memakai **`3.3V`** (`3V3`), bukan 5V.
3. **Daya ESP32-CAM (bila dipakai)**: Wajib ditenagai **Charger HP 5V 2A** terpisah untuk mencegah *brownout* saat kamera dan WiFi aktif bersamaan.
4. **Buzzer Aktif 3-pin**: Disuplai `3V3` dan dikendalikan langsung via `GPIO 25` karena modul 3-pin sudah dilengkapi transistor driver di PCB.

### C. Pinout Terkunci (Kompatibel NodeMCU ESP32S 30-pin & 38-pin)
Seluruh pin menghindari pin Flash internal (`GPIO 6–11`), UART0 (`GPIO 1, 3`), dan *strapping pins* (`GPIO 0, 2, 12, 15`), serta hanya memakai pin *input-only* (`GPIO 34`) untuk output digital komparator SW-420.

#### 1. NodeMCU ESP32S #1 (Door & Perimeter Unit)
| Komponen | Pin Modul | Pin ESP32S #1 | Keterangan |
| :--- | :--- | :--- | :--- |
| **RFID RC522** (SPI) | `3.3V` / `GND` | `3V3` / `GND` | Wajib `3.3V` |
| | `SDA (SS)` / `RST` | `GPIO 5` / `GPIO 4` | VSPI CS default + Reset |
| | `SCK` / `MOSI` / `MISO` | `GPIO 18` / `GPIO 23` / `GPIO 19` | Bus VSPI standar |
| **Servo SG90** | `Signal` (Oranye/Kuning) | `GPIO 13` | PWM output (`ESP32Servo`) |
| | `VCC` / `GND` | **`+5V` Eksternal** (pin `5V` Arduino USB terpisah) / **`GND` Arduino + `GND` ESP32** | Wajib **Common GND** |
| **Reed Switch MC-38** | Pin 1 / Pin 2 | `GPIO 26` / `GND` | `INPUT_PULLUP`; interrupt `CHANGE` |
| **Sensor Getaran SW-420** | `VCC` / `GND` / `DO` | `3V3` / `GND` / `GPIO 34` | Pin *input-only*; interrupt `RISING` |
| **LED Hijau** / **Kuning** / **Merah** | Anoda (+) | `GPIO 25` / `GPIO 27` / `GPIO 32` | Masing-masing lewat resistor 220Ω–330Ω ke `GND` |

#### 2. NodeMCU ESP32S #2 (Security Hub & Blynk)
| Komponen | Pin Modul | Pin ESP32S #2 | Keterangan |
| :--- | :--- | :--- | :--- |
| **OLED 0.96" SSD1306** (I2C) | `VCC` / `GND` | `3V3` / `GND` | Native `3.3V`, alamat I2C default `0x3C` |
| | `SDA` / `SCL` | `GPIO 21` / `GPIO 22` | Bus I2C default |
| **Modul Buzzer Aktif 3-pin** | `VCC` / `GND` / `I/O` | `3V3` / `GND` / `GPIO 25` | Driver transistor onboard |
| **LED Darurat Merah** / **Status Hijau** | Anoda (+) | `GPIO 26` / `GPIO 27` | Masing-masing lewat resistor 220Ω–330Ω ke `GND` |

### D. 4 Konstanta Kalibrasi (Disesuaikan Saat Kalibrasi)
| Konstanta | File Lokasi | Nilai Awal / Panduan Kalibrasi |
| :--- | :--- | :--- |
| `REED_OPEN_STATE` | `include/config.h` | `HIGH` (untuk MC-38 tipe NC dengan `INPUT_PULLUP`) atau `LOW` (bila tipe NO) — uji langsung saat magnet menjauh |
| `BUZZER_ACTIVE_LEVEL` | `include/config.h` | `LOW` atau `HIGH` — cek apakah modul buzzer 3-pin berbunyi saat `I/O = LOW` atau `HIGH` |
| `SERVO_LOCK_ANGLE` / `SERVO_UNLOCK_ANGLE` | `include/config.h` | Default awal `0` dan `90` derajat — sesuaikan arah putar palang di maket |
| `SFACE_COSINE_THRESHOLD` | `vision_node/config.py` | Default `0.363` — turunkan/naikkan tipis bila perlu saat kalibrasi cahaya lingkungan operasional |

---

## 6. Struktur Repository, `platformio.ini`, & Panduan Eksekusi Paralel 4 Anggota

### Pohon Direktori Repository (`SmartAccessIntrusionSystem/`)
```text
SmartAccessIntrusionSystem/
├── .gitignore                 # Wajib berisi: include/secrets.h, .pio/, .venv/, __pycache__/, *.pyc
├── platformio.ini             # 1 file root dengan [env:esp32_door] dan [env:esp32_hub]
├── README.md                  # Ringkasan proyek, Quick Start tim, & dokumentasi utama
├── include/
│   ├── mqtt_contract.h        # Kontrak final topik, enum, & timer (TIDAK BOLEH DIUBAH SEPIHAK)
│   ├── config.h               # Tabel pairing {uid, user} & konstanta kalibrasi hardware
│   ├── secrets.example.h      # Template kredensial WiFi, IP broker, & Blynk
│   └── secrets.h              # File lokal pribadi (DI-GITIGNORE, jangan di-commit)
├── src/
│   ├── esp32_door/            # Milik Anggota 2 (main.cpp + modul firmware ESP32 #1)
│   └── esp32_hub/             # Milik Anggota 3 (main.cpp + modul firmware ESP32 #2)
├── vision_node/               # Milik Anggota 1 (vision.ps1/.bat, launcher.py, main.py, image_source.py, recognizer.py, confirmation.py, mqtt_client.py, imagekit_uploader.py, config.py, enroll.py, download_models.py, test_vision_node.py, .env.example, models/, dataset/<user>/)
├── hardware/                  # Milik Anggota 4 & CAD (cad/*.stl, cad/previews/, skematik rangkaian, foto fisik)
├── tests/                     # Milik Anggota 4 (mqtt_contract.py, mqtt_simulator.py, latency_logger.py, test_simulator_and_logger.py, requirements.txt, hasil uji CSV)
└── docs/
    └── architecture.md        # Single Source of Truth arsitektur & kontrak sistem
```

### Konfigurasi `platformio.ini` Terkunci
```ini
[env]
platform = espressif32
board = nodemcu-32s
framework = arduino
monitor_speed = 115200
monitor_filters = send_on_enter

[env:esp32_door]
build_src_filter = +<esp32_door/**>
lib_deps =
    knolleary/PubSubClient @ ^2.8
    bblanchon/ArduinoJson @ ^7.0.4
    madhephaestus/ESP32Servo @ ^3.0.5
    miguelbalboa/MFRC522 @ ^1.4.11

[env:esp32_hub]
build_src_filter = +<esp32_hub/**>
lib_deps =
    knolleary/PubSubClient @ ^2.8
    bblanchon/ArduinoJson @ ^7.0.4
    blynkkk/Blynk @ ^1.3.2
    adafruit/Adafruit SSD1306 @ ^2.5.13
    adafruit/Adafruit GFX Library @ ^1.11.11
```

### Panduan Pembagian Tugas & Uji Mandiri Paralel (Zero Conflict)
| Anggota | Kepemilikan Eksklusif | Ruang Lingkup & Tugas Utama | Cara Uji Mandiri Sebelum Modul/Sensor Lain Siap |
| :--- | :--- | :--- | :--- |
| **Anggota 1** | `vision_node/` | Setup Mosquitto Windows (`0.0.0.0:1883` + Firewall), Python 3.12 `.venv` via `vision.ps1`/`vision.bat`, YuNet+SFace multi-wajah, abstraksi `ImageSource` & multi-kamera (`IMAGE_SOURCES`), konfirmasi 5 frame + cooldown `3000 ms` per `(source, user)`, serta upload snapshot event beranotasi + auto-cleanup retensi di ImageKit dan update Blynk `V5` langsung via Blynk HTTPS REST API. | **100% bisa uji langsung:** jalankan `.\vision_node\vision.ps1 test` (unit/mock test penuh), `.\vision_node\vision.ps1 dry-run` dengan Webcam/file lokal, verifikasi JSON payload ke `security/vision/result` lewat `mosquitto_sub`, dan ukur akurasi AC #1 (min. 10 uji terdaftar + 10 tidak terdaftar, jarak 30–60 cm). |
| **Anggota 2** | `src/esp32_door/` | Firmware FreeRTOS 5 task + 3 timer, Strict 1-to-1 MFA, ISR Reed + SW-420 (`IntrusionSem`), edge case `door_open` & `DISARM` saat `UNLOCKED`, kontrol Servo SG90 (+5V eksternal) & 3 LED, wiring breadboard ESP32 #1. | **Bisa langsung jalan di ESP32 #1:** pasang 3 LED untuk feedback visual; untuk uji independen sebelum sensor/modul lain terpasang, simulasikan interrupt dengan kabel jumper `GPIO 26`/`34` ke `GND`/`3V3` serta terima trigger dummy dari `mosquitto_pub` (`security/vision/result`) atau input Serial `MOCK_UID:<HEX>`. |
| **Anggota 3** | `src/esp32_hub/` | Buat Template, Datastream `V0`–`V5` (widget Image Gallery `V5` diisi langsung oleh `vision_node/` via Blynk REST API), & Event `security_alert` di Blynk Cloud; firmware FreeRTOS 4 task (`V0`–`V4` & `security_alert`) + `HeartbeatWatchdogTimer` (`7000 ms`), logika anti-false-sabotage (`NET_LOST` vs `SABOTAGE!`), OLED 4 baris, pola buzzer & LED, wiring breadboard ESP32 #2. | **Bisa langsung jalan di ESP32 #2:** pasang LED Darurat & LED Status Hijau + hubungkan Blynk Cloud; gunakan skrip dummy MQTT dari Anggota 4 untuk mengirim `door/status`, `door/alert`, & menghentikan `door/heartbeat` selama 7 detik sambil mengecek Serial Monitor, pola LED, & notifikasi Blynk. |
| **Anggota 4** | `hardware/`, `tests/`, `docs/`, `README.md` | Buat **skrip Python MQTT simulator & latency logger** di `tests/` (untuk uji mandiri Anggota 2 & 3), gambar skematik rangkaian, desain CAD (*3D modeling*), cetak 3D maket pintu & enclosure Hub, kalibrasi mekanik palang & SW-420, serta dokumentasi sistem & pengujian. | **100% bisa jalan sejak awal:** bangun simulator MQTT (`paho-mqtt` v2) & pengukur selisih timestamp AC #2–#6, susun skematik dari pinout Seksi 5C, dan mulai pemodelan 3D maket pintu. |

### Alur Integrasi Bertahap
1. **Tahap 1 — Setup & Uji Mandiri**: Setiap anggota menyiapkan environment masing-masing (`secrets.h`, Mosquitto, Blynk Cloud, `tests/mqtt_simulator.py`) dan lulus uji independen di folder kerjanya.
2. **Tahap 2 — Integrasi Vision + Door Unit**: Hubungkan `vision_node/` (Anggota 1) dengan `esp32_door` (Anggota 2) untuk memverifikasi alur MFA Strict 1-to-1, Lockout 30 detik, dan Auto-Lock 10 detik.
3. **Tahap 3 — Integrasi Door Unit + Security Hub & Blynk**: Hubungkan `esp32_door` (Anggota 2) dengan `esp32_hub` (Anggota 3) untuk memverifikasi deteksi intrusi (`< 2 detik`), watchdog sabotase (`7 detik`), sinkronisasi kontrol & notifikasi Blynk (`V0`–`V4` + `security_alert`), serta uji update snapshot `V5` langsung dari `vision_node/` via Blynk HTTPS REST API.
4. **Tahap 4 — Perakitan Maket 3D Print, Kalibrasi, & Verifikasi Akhir**: Pasang seluruh rangkaian ke maket 3D print (Anggota 4), lakukan kalibrasi 4 konstanta pada `include/config.h` & `vision_node/config.py`, lalu catat hasil uji 6 Acceptance Criteria.

---

## 7. Acceptance Criteria

### 6 Acceptance Criteria Terukur
1. **Akurasi MFA**: Kunci hanya terbuka bila wajah terdaftar terkonfirmasi **dan** UID RFID milik user tersebut valid dalam `15 detik`; akurasi wajah `≥ 90%` pada jarak `30–60 cm` dengan pencahayaan normal (min. 10 uji wajah terdaftar + 10 uji wajah tidak terdaftar).
2. **Brute Force Lockout**: 3× percobaan RFID gagal / tanpa wajah valid memicu state `LOCKOUT` selama `30 ± 0,5 detik` dan memblokir seluruh input akses selama durasi tersebut.
3. **Auto-Lock**: Setelah akses valid, servo mengunci kembali secara otomatis dalam `10 ± 0,5 detik` dan sistem kembali ke state `ARMED` (kecuali bila didahului perintah `DISARM` atau pintu masih terbuka).
4. **Latensi Deteksi Intrusi**: Saat state `ARMED`, pembukaan Reed Switch atau getaran SW-420 mengaktifkan buzzer & tampilan OLED di ESP32S #2 dalam `< 2 detik` serta mengirim event notifikasi ke Blynk.
5. **Deteksi Sabotase**: Pemutusan daya/koneksi ESP32S #1 memicu `SABOTAGE!` di ESP32S #2 secara konsisten dalam `6–8 detik` (timer watchdog `7 detik`, hanya jika Hub terhubung ke broker MQTT).
6. **Sinkronisasi Remote Command**: Perintah `ARM` / `DISARM` / `RESET_ALARM` dari Blynk mengubah state kedua ESP32S dalam `< 2 detik`.

---

## 8. Future Improvements
1. **Liveness Detection (Anti-Spoofing)**: Menambahkan deteksi kedipan mata / gerakan kepala pada `vision_node/` agar sistem tidak dapat dikelabui foto dari layar HP.
2. **Backup Power (UPS/Baterai) & Local Logging**: Menambahkan baterai cadangan pada Security Hub dan penyimpanan log akses ke SD Card/EEPROM saat WiFi atau listrik padam.
3. **Emergency Lockdown Mode**: Tombol khusus di Blynk untuk membekukan seluruh akses instan apabila kartu RFID staf hilang/dicuri.
4. **Ekspansi Multi-Zone & Sensor Fusion**: Penambahan node sensor tambahan (pintu belakang/jendela/rak server) serta penggabungan sensor pintu, getaran, dan gerak untuk menekan *false alarm* di lingkungan produksi yang bising.
