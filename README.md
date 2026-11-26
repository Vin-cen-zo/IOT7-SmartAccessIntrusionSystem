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
*(Ringkasan latar belakang masalah akses fisik, tujuan sistem MFA + deteksi intrusi/sabotase terdistribusi, serta arsitektur solusi akan dilengkapi setelah integrasi.)*

## Implementation
*(Dokumentasi implementasi 1 Laptop + 2 ESP32S, desain FreeRTOS, kontrak 5 topik MQTT, integrasi Blynk Cloud, skematik hardware, dan maket 3D print akan dilengkapi setelah integrasi.)*

## Testing and Evaluation
*(Hasil uji 6 Acceptance Criteria — Akurasi MFA >= 90%, Brute Force Lockout 30s, Auto-Lock 10s, Latensi Intrusi < 2s, Deteksi Sabotase 6–8s, dan Remote Command < 2s — akan dilengkapi setelah pengujian.)*

## Conclusion
*(Kesimpulan pencapaian sistem dan rencana pengembangan lanjutan.)*

## References
*(Daftar pustaka dan referensi teknis.)*
