"""Pencatat latensi dan durasi MQTT ke CSV untuk mengukur Acceptance Criteria #2-#6."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Optional

from mqtt_contract import (
    AUTO_LOCK_TARGET_SEC,
    COMMAND_MAX_LATENCY_SEC,
    HEARTBEAT_WATCHDOG_SEC,
    INTRUSION_MAX_LATENCY_SEC,
    LOCKOUT_TARGET_SEC,
    SABOTAGE_MAX_SEC,
    SABOTAGE_MIN_SEC,
    TIMER_TOLERANCE_SEC,
    TOPIC_DOOR_ALERT,
    TOPIC_DOOR_HEARTBEAT,
    TOPIC_DOOR_STATUS,
    TOPIC_HUB_COMMAND,
    TOPIC_WILDCARD,
)

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover - runtime dependency check
    mqtt = None  # type: ignore[assignment]


@dataclass
class MeasurementRow:
    """Satu baris hasil pengukuran Acceptance Criteria untuk disimpan ke CSV."""

    timestamp_iso: str
    ac_id: str
    metric: str
    expected_rule: str
    measured_sec: float
    passed: bool
    detail: str


COMMAND_EXPECTED_STATE: dict[str, set[str]] = {
    "ARM": {"ARMED"},
    "DISARM": {"DISARMED"},
    "RESET_ALARM": {"ARMED"},
}


class LatencyTracker:
    """State tracker murni untuk menghitung metrik AC #2-#6 secara deterministik."""

    def __init__(self) -> None:
        self.rows: list[MeasurementRow] = []
        self._unlocked_at: Optional[float] = None
        self._lockout_at: Optional[float] = None
        self._last_heartbeat_at: Optional[float] = None
        self._sabotage_reported = False
        self._pending_cmd: Optional[tuple[str, float]] = None
        self._intrusion_trigger_at: Optional[float] = None
        self._intrusion_alert_at: Optional[float] = None

    def _record(
        self,
        ac_id: str,
        metric: str,
        expected_rule: str,
        measured_sec: float,
        passed: bool,
        detail: str,
    ) -> MeasurementRow:
        row = MeasurementRow(
            timestamp_iso=datetime.now().isoformat(timespec="milliseconds"),
            ac_id=ac_id,
            metric=metric,
            expected_rule=expected_rule,
            measured_sec=round(measured_sec, 3),
            passed=passed,
            detail=detail,
        )
        self.rows.append(row)
        return row

    def mark_intrusion_trigger(self, now: Optional[float] = None) -> None:
        """Tandai waktu pemicu fisik intrusi (mis. saat magnet dilepas / sensor digetarkan)."""
        self._intrusion_trigger_at = time.monotonic() if now is None else now

    def mark_intrusion_hub_observed(self, now: Optional[float] = None) -> Optional[MeasurementRow]:
        """Tandai waktu buzzer/OLED ESP32 #2 berbunyi setelah alert intrusi."""
        ts = time.monotonic() if now is None else now
        ref = self._intrusion_trigger_at or self._intrusion_alert_at
        if ref is None:
            return None
        elapsed = ts - ref
        self._intrusion_trigger_at = None
        self._intrusion_alert_at = None
        return self._record(
            ac_id="AC #4",
            metric="intrusion_to_hub_obs",
            expected_rule=f"<{INTRUSION_MAX_LATENCY_SEC:.1f}s",
            measured_sec=elapsed,
            passed=elapsed < INTRUSION_MAX_LATENCY_SEC,
            detail="manual_hub_observation",
        )

    def mark_sabotage_hub_observed(self, now: Optional[float] = None) -> Optional[MeasurementRow]:
        """Tandai waktu OLED ESP32 #2 menampilkan SABOTAGE! setelah heartbeat terakhir."""
        ts = time.monotonic() if now is None else now
        if self._last_heartbeat_at is None:
            return None
        elapsed = ts - self._last_heartbeat_at
        self._sabotage_reported = True
        return self._record(
            ac_id="AC #5",
            metric="sabotage_detection_obs",
            expected_rule=f"{SABOTAGE_MIN_SEC:.0f}-{SABOTAGE_MAX_SEC:.0f}s",
            measured_sec=elapsed,
            passed=SABOTAGE_MIN_SEC <= elapsed <= SABOTAGE_MAX_SEC,
            detail="manual_oled_sabotage_observation",
        )

    def check_heartbeat_timeout(self, now: Optional[float] = None) -> Optional[MeasurementRow]:
        """Periksa apakah heartbeat hilang melampaui ambang watchdog 7 detik."""
        ts = time.monotonic() if now is None else now
        if self._last_heartbeat_at is None or self._sabotage_reported:
            return None
        elapsed = ts - self._last_heartbeat_at
        if elapsed >= HEARTBEAT_WATCHDOG_SEC:
            self._sabotage_reported = True
            return self._record(
                ac_id="AC #5",
                metric="heartbeat_watchdog_timeout",
                expected_rule=f"{SABOTAGE_MIN_SEC:.0f}-{SABOTAGE_MAX_SEC:.0f}s",
                measured_sec=elapsed,
                passed=SABOTAGE_MIN_SEC <= elapsed <= SABOTAGE_MAX_SEC,
                detail="no_heartbeat_for_7s",
            )
        return None

    def process_message(
        self,
        topic: str,
        payload_text: str,
        now: Optional[float] = None,
    ) -> list[MeasurementRow]:
        """Proses satu pesan MQTT dan kembalikan row pengukuran baru (bila ada)."""
        ts = time.monotonic() if now is None else now
        try:
            data = json.loads(payload_text)
        except json.JSONDecodeError:
            return []

        emitted: list[MeasurementRow] = []

        if topic == TOPIC_DOOR_HEARTBEAT:
            self._last_heartbeat_at = ts
            self._sabotage_reported = False
            return emitted

        if topic == TOPIC_HUB_COMMAND:
            cmd = str(data.get("cmd", ""))
            if cmd in COMMAND_EXPECTED_STATE:
                self._pending_cmd = (cmd, ts)
            return emitted

        if topic == TOPIC_DOOR_ALERT:
            alert_type = str(data.get("type", ""))
            if alert_type == "BRUTE_FORCE" and self._lockout_at is None:
                self._lockout_at = ts
            elif alert_type in ("FORCED_ENTRY", "VIBRATION"):
                self._intrusion_alert_at = ts
                if self._intrusion_trigger_at is not None:
                    elapsed = ts - self._intrusion_trigger_at
                    self._intrusion_trigger_at = None
                    emitted.append(
                        self._record(
                            ac_id="AC #4",
                            metric="intrusion_mqtt_latency",
                            expected_rule=f"<{INTRUSION_MAX_LATENCY_SEC:.1f}s",
                            measured_sec=elapsed,
                            passed=elapsed < INTRUSION_MAX_LATENCY_SEC,
                            detail=f"alert={alert_type}",
                        )
                    )
            return emitted

        if topic == TOPIC_DOOR_STATUS:
            state = str(data.get("state", ""))
            door_open = bool(data.get("door_open", False))
            self._handle_door_status(state, door_open, ts, emitted)

        return emitted

    def _handle_door_status(
        self,
        state: str,
        door_open: bool,
        ts: float,
        emitted: list[MeasurementRow],
    ) -> None:
        if self._pending_cmd is not None:
            cmd, cmd_ts = self._pending_cmd
            if state in COMMAND_EXPECTED_STATE[cmd]:
                elapsed = ts - cmd_ts
                self._pending_cmd = None
                emitted.append(
                    self._record(
                        ac_id="AC #6",
                        metric=f"remote_cmd_{cmd}",
                        expected_rule=f"<{COMMAND_MAX_LATENCY_SEC:.1f}s",
                        measured_sec=elapsed,
                        passed=elapsed < COMMAND_MAX_LATENCY_SEC,
                        detail=f"cmd={cmd}->state={state}",
                    )
                )

        if state == "UNLOCKED":
            self._unlocked_at = ts
        elif state == "ARMED" and self._unlocked_at is not None and not door_open:
            elapsed = ts - self._unlocked_at
            self._unlocked_at = None
            passed = abs(elapsed - AUTO_LOCK_TARGET_SEC) <= TIMER_TOLERANCE_SEC
            emitted.append(
                self._record(
                    ac_id="AC #3",
                    metric="auto_lock_duration",
                    expected_rule=f"{AUTO_LOCK_TARGET_SEC:.0f}+-{TIMER_TOLERANCE_SEC:.1f}s",
                    measured_sec=elapsed,
                    passed=passed,
                    detail="UNLOCKED->ARMED",
                )
            )
        elif state == "DISARMED" and self._unlocked_at is not None:
            self._unlocked_at = None

        if state == "LOCKOUT":
            if self._lockout_at is None:
                self._lockout_at = ts
        elif state == "ARMED" and self._lockout_at is not None:
            elapsed = ts - self._lockout_at
            self._lockout_at = None
            passed = abs(elapsed - LOCKOUT_TARGET_SEC) <= TIMER_TOLERANCE_SEC
            emitted.append(
                self._record(
                    ac_id="AC #2",
                    metric="lockout_duration",
                    expected_rule=f"{LOCKOUT_TARGET_SEC:.0f}+-{TIMER_TOLERANCE_SEC:.1f}s",
                    measured_sec=elapsed,
                    passed=passed,
                    detail="LOCKOUT->ARMED",
                )
            )
        elif state == "DISARMED" and self._lockout_at is not None:
            self._lockout_at = None


def write_csv_rows(csv_path: Path, rows: list[MeasurementRow]) -> None:
    """Tulis seluruh MeasurementRow ke file CSV."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["timestamp_iso", "ac_id", "metric", "expected_rule", "measured_sec", "passed", "detail"]
        )
        for r in rows:
            writer.writerow(
                [r.timestamp_iso, r.ac_id, r.metric, r.expected_rule, f"{r.measured_sec:.3f}", r.passed, r.detail]
            )


def _print_row(row: MeasurementRow) -> None:
    verdict = "PASS" if row.passed else "FAIL"
    print(
        f"[{row.ac_id}] {row.metric} = {row.measured_sec:.3f}s "
        f"(target {row.expected_rule}) -> {verdict} [{row.detail}]"
    )


def run_logger(broker: str, port: int, output_csv: Path) -> int:
    """Jalankan subscriber MQTT + pencatat CSV + marker terminal interaktif."""
    if mqtt is None:
        raise SystemExit(
            "Modul 'paho-mqtt' belum terpasang. Jalankan: pip install -r tests/requirements.txt"
        )
    tracker = LatencyTracker()
    lock = threading.Lock()
    stop_event = threading.Event()
    connected = threading.Event()

    def on_connect(
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: Optional[mqtt.Properties],
    ) -> None:
        if reason_code == 0:
            connected.set()
            client.subscribe(TOPIC_WILDCARD, qos=0)
            print(f"[LOGGER] Terhubung ke {broker}:{port}, memantau {TOPIC_WILDCARD}")
        else:
            print(f"[LOGGER] Gagal konek, reason_code={reason_code}")

    def on_message(client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        text = msg.payload.decode("utf-8", errors="replace")
        with lock:
            rows = tracker.process_message(msg.topic, text)
            for row in rows:
                _print_row(row)
                write_csv_rows(output_csv, tracker.rows)

    def watchdog_loop() -> None:
        while not stop_event.is_set():
            with lock:
                row = tracker.check_heartbeat_timeout()
                if row is not None:
                    _print_row(row)
                    write_csv_rows(output_csv, tracker.rows)
            stop_event.wait(0.2)

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="iot7_latency_logger",
        protocol=mqtt.MQTTv311,
    )
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(broker, port, keepalive=60)
    client.loop_start()

    if not connected.wait(timeout=5.0):
        client.loop_stop()
        print(f"[ERROR] Timeout koneksi ke {broker}:{port}", file=sys.stderr)
        return 1

    wd_thread = threading.Thread(target=watchdog_loop, daemon=True)
    wd_thread.start()

    print(
        "\nPerintah manual terminal (opsional saat uji fisik AC #4 & #5):\n"
        "  t + Enter : Tandai waktu mulai pemicu intrusi fisik (AC #4)\n"
        "  i + Enter : Tandai waktu buzzer/OLED ESP32 #2 berbunyi (AC #4)\n"
        "  s + Enter : Tandai waktu OLED ESP32 #2 tampilkan SABOTAGE! (AC #5)\n"
        "  q + Enter : Simpan CSV dan keluar\n"
    )

    try:
        while not stop_event.is_set():
            cmd = input().strip().lower()
            with lock:
                row: Optional[MeasurementRow] = None
                if cmd == "t":
                    tracker.mark_intrusion_trigger()
                    print("[MARK] Timestamp pemicu intrusi dicatat.")
                elif cmd == "i":
                    row = tracker.mark_intrusion_hub_observed()
                elif cmd == "s":
                    row = tracker.mark_sabotage_hub_observed()
                elif cmd == "q":
                    break
                if row is not None:
                    _print_row(row)
                    write_csv_rows(output_csv, tracker.rows)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        stop_event.set()
        wd_thread.join(timeout=1.0)
        client.disconnect()
        client.loop_stop()
        with lock:
            write_csv_rows(output_csv, tracker.rows)
            print(f"\n[SAVED] {len(tracker.rows)} baris tersimpan ke {output_csv}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pencatat latensi MQTT IOT-7 ke CSV untuk verifikasi AC #2-#6."
    )
    parser.add_argument("--broker", default="127.0.0.1", help="IP broker Mosquitto")
    parser.add_argument("--port", type=int, default=1883, help="Port broker Mosquitto")
    default_out = Path("tests") / f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    parser.add_argument("--output", type=Path, default=default_out, help="Path file CSV output")
    args = parser.parse_args(argv)
    return run_logger(args.broker, args.port, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
