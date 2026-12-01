# 3D Print Maket (`.stl`) & Panduan Cetak — IOT-7

Seluruh file `.stl` di folder ini sudah diverifikasi terhadap dimensi datasheet komponen asli, kompatibilitas bed printer `<= 220 x 220 mm` (Digilab / printer Pak Taufiq), serta kontrak `docs/architecture.md` dan `hardware/README.md`.

## Daftar File Siap Print (`.stl`)

| File | Dimensi Bed (`L x W x H`) | `Z_min` | Catatan Slicer & Isi |
| :--- | :---: | :---: | :--- |
| `01_Security_Hub_Box.stl` | `102,0 x 154,0 x 58,0 mm` | `0,00 mm` | Box `102x72x58 mm` (rongga `97,2x67,2x55,6 mm`, muat Breadboard 400-pt + ESP32S #2 + kabel Dupont + PCB tutup), rel breadboard `58,5 mm`, slot USB kiri (`Z=15..31 mm`), tutup *snap-fit* (OLED `25x15 mm` offset kaca + 4x M2 `23,6x23,6 mm`, Buzzer `O13 mm`, 2 LED `O5,3 mm`). **Support OFF**. |
| `02_Door_Frame_and_Base.stl` | `184,0 x 158,0 x 148,0 mm` | `0,00 mm` | Kusen + baseplate dengan tray belakang **Breadboard 400-pt** (`86x58,5 mm`) & **Arduino Uno R3 5V** (`70x54,5 mm` + margin USB-B kanan), poket RC522 (`40,6x60,6 mm`, 4x M3 `33x53 mm`), 3 LED `O5,3 mm`, poket SG90 hadap **belakang/dalam** (M2 `27,5 mm`), dudukan MC-38 belakang `TopLintel`, dudukan SW-420 di `Z=40 mm`. **Support: Touching Buildplate** (khusus lintel atas). |
| `03_Door_Leaf_and_Latch.stl` | `103,5 x 128,5 x 31,0 mm` | `0,00 mm` | 3 part datar: daun pintu (`76,8x128,5x6 mm`) dengan engsel koaksial `O2,4 mm` (bebas ayun `95 deg`), blok pengait grendel C-hook anti-*stall* & aman benturan pilar, poket magnet MC-38, `ServoLatchArm`, dan `DoorKnob` terpisah (pasang dari sisi depan). **Support OFF**. |

### Rekomendasi Slicer & Perakitan
- **Material:** PLA `1,75 mm` (`Nozzle 0,4 mm`, Layer Height `0,20 mm`, Wall `3` perimeters / `1,2 mm`, Infill `15-20%` Gyroid/Grid).
- **Hardware Tambahan:** Kawat / filamen PLA `1,75 mm` untuk pin engsel (`O2,4 mm`), `4x` baut M3 (RC522), `1x` baut M3 (SW-420), `2x` baut M2 (SG90), `4x` baut M2 (OLED).
- **Arsitektur Fisik:** Unit Pintu dan Security Hub **terpisah penuh tanpa kabel antar-unit** (komunikasi WiFi + MQTT, daya USB masing-masing) agar pengujian sabotase berjalan valid.

---

## Preview & Diagram Teknis

### Arsitektur & Pemetaan Komponen
![Arsitektur & Pemetaan Komponen](previews/diagram_01_arsitektur_komponen.png)

### Panduan Cetak 3D & Dimensi STL
![Panduan Cetak 3D](previews/diagram_02_panduan_print_3d.png)

### Render Rakitan 3D (Depan, Belakang, & X-Ray Hub)
| Tampak Depan | Tampak Belakang (SG90 Dalam, Tray BB & Arduino) | X-Ray Security Hub |
| :---: | :---: | :---: |
| ![Tampak Depan](previews/preview_front_iso.png) | ![Tampak Belakang](previews/preview_rear_iso.png) | ![X-Ray Hub](previews/preview_hub_xray.png) |
