# Simulator & Pengujian (`tests/`) — Anggota 4

Folder ini berisi simulator MQTT, pencatat latensi untuk verifikasi Acceptance Criteria #2–#6, dan hasil pengujian sistem sesuai kontrak [docs/architecture.md](../docs/architecture.md).

## Struktur File
- `mqtt_contract.py` — Konstanta 5 topik MQTT, aturan `retain`, enum resmi, dan pembentuk payload JSON.
- `mqtt_simulator.py` — Simulator MQTT berbasis `paho-mqtt` v2 untuk uji mandiri `esp32_door` (Anggota 2) dan `esp32_hub` (Anggota 3) sebelum seluruh perangkat terintegrasi.
- `latency_logger.py` — Subscriber `security/#` yang menghitung otomatis durasi/latensi AC #2–#6 dan mengekspornya ke file `.csv`.
- `test_simulator_and_logger.py` — Unit test untuk memastikan kesesuaian payload, aturan `retain`, dan perhitungan `LatencyTracker`.
- `requirements.txt` — Dependensi Python (`paho-mqtt>=2.0.0`).

---

## 1. Instalasi Lingkungan Python
Disarankan memakai Python 3.11/3.12 dan virtual environment:

```powershell
python -m venv tests/.venv
tests\.venv\Scripts\Activate.ps1
pip install -r tests/requirements.txt
```

---

## 2. Cara Pakai `mqtt_simulator.py`

### Mode Interaktif (Menu Terminal)
```powershell
python tests/mqtt_simulator.py --broker 127.0.0.1
```

### Mode CLI / Skenario Uji Mandiri
- **Uji Anggota 2 (`esp32_door`) — kirim wajah valid agar tinggal tap RFID:**
  ```powershell
  python tests/mqtt_simulator.py --broker <IP_BROKER> scenario --name door_mfa --user andi
  ```
- **Uji Anggota 3 (`esp32_hub`) — simulasi intrusi `FORCED_ENTRY`:**
  ```powershell
  python tests/mqtt_simulator.py --broker <IP_BROKER> scenario --name hub_intrusion
  ```
- **Uji Anggota 3 (`esp32_hub`) — simulasi `BRUTE_FORCE` + `LOCKOUT`:**
  ```powershell
  python tests/mqtt_simulator.py --broker <IP_BROKER> scenario --name hub_bruteforce
  ```
- **Uji Anggota 3 (`esp32_hub`) — simulasi `SABOTAGE!` (heartbeat putus 7 detik):**
  ```powershell
  python tests/mqtt_simulator.py --broker <IP_BROKER> scenario --name hub_sabotage
  ```
- **Pantau seluruh pesan MQTT (`security/#`):**
  ```powershell
  python tests/mqtt_simulator.py --broker <IP_BROKER> monitor
  ```

---

## 3. Cara Pakai `latency_logger.py` (Pengukuran AC #2–#6)
Jalankan logger saat skenario pengujian berlangsung:

```powershell
python tests/latency_logger.py --broker <IP_BROKER> --output tests/results_integrasi.csv
```

Metrik yang otomatis tercatat ke CSV:
- **AC #2 (`LOCKOUT` 30 ± 0,5 s)**: dari `BRUTE_FORCE` / `state=LOCKOUT` hingga kembali `ARMED`.
- **AC #3 (`Auto-Lock` 10 ± 0,5 s)**: dari `state=UNLOCKED` hingga kembali `ARMED`.
- **AC #4 (`Intrusi` < 2 s)**: tekan `t` + `Enter` saat memicu sensor fisik, lalu `i` + `Enter` saat OLED/buzzer Hub aktif (atau otomatis saat alert diterima).
- **AC #5 (`Sabotase` 6–8 s)**: dihitung otomatis saat `security/door/heartbeat` terhenti `>= 7 s` (bisa juga tekan `s` + `Enter` saat OLED menampilkan `SABOTAGE!`).
- **AC #6 (`Remote Command` < 2 s)**: dari `security/hub/command` (`ARM`/`DISARM`/`RESET_ALARM`) hingga `security/door/status` berubah sesuai perintah.

---

## 4. Menjalankan Unit Test
```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```
