# Hardware, Skematik, & Spesifikasi Mekanik 3D Print

Folder ini menyimpan seluruh artefak perancangan fisik sistem:
- `schematics/` — skematik rangkaian lengkap ESP32S #1 (`esp32_door`) dan ESP32S #2 (`esp32_hub`).
- `cad/` — file desain 3D (`.stl` / CAD) untuk maket pintu dan *enclosure* Security Hub.
- `photos/` — dokumentasi foto rangkaian fisik asli dan hasil perakitan maket.

---

## 1. Gambaran Arsitektur Fisik (2 Unit Terpisah)

Sistem dibangun menjadi **dua unit fisik yang terpisah** agar pemutusan daya pada unit pintu tetap terdeteksi sebagai sabotase oleh unit Security Hub:

### A. Unit 1 — Maket Pintu (`esp32_door`)
Berupa miniatur kusen berdiri dan daun pintu berengsel hasil cetak 3D, dilengkapi kompartemen/jalur belakang untuk breadboard ESP32S #1 dan board Arduino 5V (catu daya Servo SG90).

```text
Tampak Depan Maket Pintu:
+------------------------------------------+
|  [ESP32-CAM*]   [LED: H / K / M]         |
|  +-----------+  +---------------------+  |
|  |  Kusen    |  |   Daun Pintu        |  |
|  |           |  |   (Engsel)          |  |
|  | [RC522]   |  |                     |  |
|  |           |  |  [Magnet] | [Reed]  |  |
|  |           |  |  [Palang Servo]     |  |
|  +-----------+  +---------------------+  |
|  *Opsional; SW-420 & Breadboard di sisi  |
|   belakang/dalam kusen agar rapi.        |
+------------------------------------------+
```

- **Sisi Depan Kusen**: Dudukan **RFID RC522** (permukaan bebas penghalang logam/kabel tebal), **3 LED indikator** (Hijau, Kuning, Merah), dan dudukan opsional **ESP32-CAM** menghadap pengguna.
- **Tepi Kusen & Daun Pintu**: **Reed Switch MC-38** (bagian berkabel di kusen, bagian magnet sejajar di tepi daun pintu).
- **Sisi Dalam Pintu / Kusen**: **Servo SG90** dengan palang kunci ringan yang masuk ke slot penahan di kusen saat posisi terkunci (`SERVO_LOCK_ANGLE`), serta **Sensor Getaran SW-420** yang menempel kaku langsung ke struktur kusen/daun pintu agar getaran tersalur optimal.
- **Sisi Belakang**: Dudukan/jalur kabel menuju breadboard ESP32S #1 dan board Arduino 5V dengan *common GND*.

### B. Unit 2 — *Enclosure* Security Hub (`esp32_hub`)
Berupa kotak/*casing* terpisah secara fisik dari Unit Pintu untuk menampung breadboard/modul ESP32S #2:
- **Panel Depan/Atas**: Jendela **OLED 0.96" I2C SSD1306**, lubang akustik **Modul Buzzer Aktif 3-pin**, dan **2 lubang LED 5 mm** (Merah darurat & Hijau status).
- **Sisi Samping/Belakang**: Bukaan port USB untuk suplai daya ESP32S #2.

---

## 2. Spesifikasi *Mounting* & Dimensi Acuan 3D Print

| Komponen | Dimensi Acuan | Ketentuan *Mounting* & Toleransi |
| :--- | :--- | :--- |
| **Servo SG90** | Bodi `~22.5 × 12 × 22.5 mm`, jarak lubang baut `~27.5 mm` | Slot penahan palang di kusen dibuat longgar agar palang bergerak bebas tanpa gesekan berat/*stall* (menjaga arus di bawah batas polyfuse USB Arduino `~500 mA`). |
| **RFID RC522** | PCB `~40 × 60 mm` | Dipasang rata di permukaan luar kusen/pintu tanpa pelat logam di depan antena agar jarak baca `2–3 cm` tetap optimal. |
| **Reed Switch MC-38** | Unit saklar + magnet | Dipasang sejajar di tepi atas/samping pintu; celah saat pintu tertutup `< 10 mm`. |
| **Sensor Getaran SW-420** | PCB `~32 × 14 mm` | Dipasang kaku (baut/dudukan rapat) ke badan kusen atau daun pintu; sisakan akses ke trimpot pengatur sensitivitas. |
| **OLED 0.96" SSD1306** | PCB `~27 × 27 mm`, area layar `~25 × 14 mm` | Jendela panel depan disesuaikan dengan area aktif layar + 4 lubang baut M2. |
| **LED Indikator (5 mm)** | Diameter `5 mm` | Lubang panel `Ø 5.2 mm` (3 lubang di Unit Pintu, 2 lubang di Unit Hub). |
| **Buzzer Aktif 3-pin** | Modul PCB 3-pin | Hadapkan corong buzzer ke lubang/kisi akustik agar suara alarm tidak teredam. |

---

## 3. Parameter Desain Mekanik & Cetak 3D

1. **Toleransi Cetak (*Clearance*)**: Berikan *clearance* **`0.3–0.5 mm`** pada engsel pintu, slot palang kunci, dan sambungan *snap-fit* casing.
2. **Beban Mekanik Servo**: Palang kunci dan daun pintu didesain ringan agar torsi SG90 cukup dan terhindar dari kondisi *stall* saat mengunci.
3. **Manajemen Kabel (*Cable Routing*)**: Sediakan kanal kabel di belakang kusen dengan akses terbuka ke port USB **ESP32S #1**, **ESP32S #2**, dan **board Arduino 5V** untuk pemrograman dan suplai daya.
4. **Kelistrikan**: Seluruh pengkabelan dan aturan tegangan (termasuk *common GND* Arduino 5V ↔ ESP32S #1 dan suplai `3.3V` RC522) mengikuti Seksi 5B–5C pada [docs/architecture.md](../docs/architecture.md).
