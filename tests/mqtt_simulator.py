"""Simulator MQTT (paho-mqtt v2) untuk uji mandiri esp32_door, esp32_hub, dan integrasi."""

from __future__ import annotations

import argparse
from datetime import datetime
import sys
import threading
import time
from typing import Any, Optional

from mqtt_contract import (
    ALERT_DETAILS,
    DOOR_STATES,
    HEARTBEAT_INTERVAL_SEC,
    HUB_COMMANDS,
    RETAIN_RULES,
    TOPIC_DOOR_ALERT,
    TOPIC_DOOR_HEARTBEAT,
    TOPIC_DOOR_STATUS,
    TOPIC_HUB_COMMAND,
    TOPIC_VISION_RESULT,
    TOPIC_WILDCARD,
    build_door_alert_payload,
    build_door_status_payload,
    build_heartbeat_payload,
    build_hub_command_payload,
    build_vision_payload,
    encode_json,
)

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover - runtime dependency check
    mqtt = None  # type: ignore[assignment]


class SimulatorClient:
    """Wrapper klien paho-mqtt v2 dengan heartbeat background dan monitor trafik."""

    def __init__(self, broker: str, port: int = 1883, client_id: str = "iot7_simulator") -> None:
        if mqtt is None:
            raise SystemExit(
                "Modul 'paho-mqtt' belum terpasang. Jalankan: pip install -r tests/requirements.txt"
            )
        self.broker = broker
        self.port = int(port)
        self.connected_event = threading.Event()
        self.monitor_enabled = False
        self._hb_stop = threading.Event()
        self._hb_thread: Optional[threading.Thread] = None
        self._hb_state = "ARMED"
        self._hb_lock = threading.Lock()
        self._start_time = time.monotonic()

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: Optional[mqtt.Properties],
    ) -> None:
        if reason_code == 0:
            self.connected_event.set()
            client.subscribe(TOPIC_WILDCARD, qos=0)
            print(f"[MQTT] Terhubung ke {self.broker}:{self.port}")
        else:
            print(f"[MQTT] Gagal konek, reason_code={reason_code}")

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: Optional[mqtt.Properties],
    ) -> None:
        self.connected_event.clear()
        print(f"[MQTT] Terputus dari broker (reason_code={reason_code})")

    def _on_message(
        self,
        client: mqtt.Client,
        userdata: Any,
        msg: mqtt.MQTTMessage,
    ) -> None:
        if not self.monitor_enabled:
            return
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        text = msg.payload.decode("utf-8", errors="replace")
        print(f"[{ts}] [RX] {msg.topic} (retain={msg.retain}) -> {text}")

    def connect(self, timeout_sec: float = 5.0) -> None:
        """Hubungkan ke broker Mosquitto dan tunggu hingga siap."""
        self.client.connect(self.broker, self.port, keepalive=60)
        self.client.loop_start()
        if not self.connected_event.wait(timeout=timeout_sec):
            self.close()
            raise ConnectionError(
                f"Timeout menghubungkan ke broker {self.broker}:{self.port}"
            )

    def close(self) -> None:
        """Hentikan heartbeat dan putuskan koneksi MQTT."""
        self.stop_heartbeat()
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()

    def publish_contract(self, topic: str, payload: dict[str, Any]) -> bool:
        """Publish payload sesuai aturan retain & QoS 0 pada docs/architecture.md."""
        retain = RETAIN_RULES[topic]
        raw = encode_json(payload)
        info = self.client.publish(topic, payload=raw, qos=0, retain=retain)
        ok = info.rc == mqtt.MQTT_ERR_SUCCESS
        status = "TX" if ok else f"ERR rc={info.rc}"
        print(f"[{status}] {topic} (retain={retain}) -> {raw}")
        return ok

    def set_heartbeat_state(self, state: str) -> None:
        """Ubah field state pada heartbeat periodik."""
        if state not in DOOR_STATES:
            raise ValueError(f"State tidak valid: {state}")
        with self._hb_lock:
            self._hb_state = state

    def start_heartbeat(self, state: str = "ARMED") -> None:
        """Mulai publish security/door/heartbeat tiap 2000 ms."""
        self.set_heartbeat_state(state)
        if self._hb_thread and self._hb_thread.is_alive():
            print("[HB] Heartbeat sudah berjalan.")
            return
        self._hb_stop.clear()
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._hb_thread.start()
        print(f"[HB] Heartbeat dimulai (interval {HEARTBEAT_INTERVAL_SEC:.0f}s).")

    def stop_heartbeat(self) -> None:
        """Hentikan heartbeat (untuk menguji watchdog SABOTAGE! 7 detik)."""
        if not self._hb_thread or not self._hb_thread.is_alive():
            return
        self._hb_stop.set()
        self._hb_thread.join(timeout=2.0)
        self._hb_thread = None
        print("[HB] Heartbeat dihentikan (tunggu ~7 detik untuk uji SABOTAGE!).")

    def _heartbeat_loop(self) -> None:
        while not self._hb_stop.is_set():
            with self._hb_lock:
                state = self._hb_state
            uptime = int(time.monotonic() - self._start_time)
            self.publish_contract(
                TOPIC_DOOR_HEARTBEAT,
                build_heartbeat_payload(uptime=uptime, state=state),
            )
            self._hb_stop.wait(HEARTBEAT_INTERVAL_SEC)


def run_scenario(sim: SimulatorClient, scenario: str, user: str) -> None:
    """Jalankan skenario uji otomatis untuk Anggota 2 atau Anggota 3."""
    if scenario == "door_mfa":
        print(f"[SCENARIO] Kirim wajah valid '{user}' -> tap RFID fisik dalam 15 detik.")
        sim.publish_contract(
            TOPIC_VISION_RESULT,
            build_vision_payload(user=user, face_valid=True, score=0.62),
        )
        return

    if scenario == "hub_intrusion":
        print("[SCENARIO] Simulasi pintu ARMED lalu terjadi FORCED_ENTRY.")
        sim.publish_contract(TOPIC_DOOR_STATUS, build_door_status_payload("ARMED", "none", False))
        time.sleep(1.0)
        sim.publish_contract(TOPIC_DOOR_STATUS, build_door_status_payload("ALARM", "none", True))
        sim.publish_contract(TOPIC_DOOR_ALERT, build_door_alert_payload("FORCED_ENTRY"))
        return

    if scenario == "hub_bruteforce":
        print("[SCENARIO] Simulasi 3x gagal akses -> BRUTE_FORCE + LOCKOUT.")
        sim.publish_contract(TOPIC_DOOR_ALERT, build_door_alert_payload("BRUTE_FORCE"))
        sim.publish_contract(TOPIC_DOOR_STATUS, build_door_status_payload("LOCKOUT", "none", False))
        return

    if scenario == "hub_sabotage":
        print("[SCENARIO] Heartbeat aktif 6 detik, lalu diputus 9 detik untuk uji SABOTAGE! (7s).")
        sim.publish_contract(TOPIC_DOOR_STATUS, build_door_status_payload("ARMED", "none", False))
        sim.start_heartbeat("ARMED")
        time.sleep(6.2)
        sim.stop_heartbeat()
        print("[SCENARIO] Menunggu 9 detik (amati OLED / Blynk berubah ke SABOTAGE!)...")
        time.sleep(9.0)
        return

    raise ValueError(f"Skenario tidak dikenal: {scenario}")


def interactive_loop(sim: SimulatorClient) -> None:
    """Menu interaktif terminal untuk simulasi manual seluruh topik MQTT."""
    menu = (
        "\n=== IOT-7 MQTT Simulator ===\n"
        "1. Vision Valid      (security/vision/result -> face_valid=true)\n"
        "2. Vision Unknown    (security/vision/result -> face_valid=false)\n"
        "3. Door Status       (security/door/status, retain=true)\n"
        "4. Door Alert        (FORCED_ENTRY / VIBRATION / BRUTE_FORCE)\n"
        "5. Hub Command       (ARM / DISARM / RESET_ALARM)\n"
        "6. Start Heartbeat   (tiap 2 detik)\n"
        "7. Stop Heartbeat    (uji watchdog SABOTAGE! 7 detik)\n"
        "8. Toggle Monitor RX (on/off tampilkan pesan masuk)\n"
        "9. Jalankan Skenario (door_mfa / hub_intrusion / hub_bruteforce / hub_sabotage)\n"
        "0. Keluar\n"
    )
    while True:
        print(menu)
        choice = input("Pilih [0-9]: ").strip()
        if choice == "0":
            break
        if choice == "1":
            user = input("Username terdaftar (default 'andi'): ").strip() or "andi"
            score_raw = input("Skor cosine (default 0.62): ").strip() or "0.62"
            sim.publish_contract(
                TOPIC_VISION_RESULT,
                build_vision_payload(user=user, face_valid=True, score=float(score_raw)),
            )
        elif choice == "2":
            sim.publish_contract(
                TOPIC_VISION_RESULT,
                build_vision_payload(user="unknown", face_valid=False, score=0.18),
            )
        elif choice == "3":
            state = (input(f"State {DOOR_STATES} (default ARMED): ").strip().upper() or "ARMED")
            user = input("User (default 'none'): ").strip() or "none"
            door_open = input("door_open? [y/N]: ").strip().lower() == "y"
            sim.publish_contract(
                TOPIC_DOOR_STATUS,
                build_door_status_payload(state=state, user=user, door_open=door_open),
            )
            sim.set_heartbeat_state(state)
        elif choice == "4":
            alert = (
                input(f"Tipe alert {tuple(ALERT_DETAILS)} (default FORCED_ENTRY): ")
                .strip()
                .upper()
                or "FORCED_ENTRY"
            )
            sim.publish_contract(TOPIC_DOOR_ALERT, build_door_alert_payload(alert))
        elif choice == "5":
            cmd = (input(f"Command {HUB_COMMANDS} (default ARM): ").strip().upper() or "ARM")
            sim.publish_contract(TOPIC_HUB_COMMAND, build_hub_command_payload(cmd))
        elif choice == "6":
            state = (input(f"State heartbeat {DOOR_STATES} (default ARMED): ").strip().upper() or "ARMED")
            sim.start_heartbeat(state)
        elif choice == "7":
            sim.stop_heartbeat()
        elif choice == "8":
            sim.monitor_enabled = not sim.monitor_enabled
            print(f"[MONITOR] RX log = {'ON' if sim.monitor_enabled else 'OFF'}")
        elif choice == "9":
            sc = input("Nama skenario (door_mfa/hub_intrusion/hub_bruteforce/hub_sabotage): ").strip()
            usr = input("User jika perlu (default 'andi'): ").strip() or "andi"
            run_scenario(sim, sc, usr)
        else:
            print("[WARN] Pilihan tidak dikenal.")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simulator MQTT IOT-7 (paho-mqtt v2) untuk uji mandiri & integrasi."
    )
    parser.add_argument("--broker", default="127.0.0.1", help="IP broker Mosquitto (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=1883, help="Port broker MQTT (default: 1883)")
    sub = parser.add_subparsers(dest="mode")

    p_vis = sub.add_parser("vision", help="Publish security/vision/result")
    p_vis.add_argument("--user", default="andi")
    p_vis.add_argument("--invalid", action="store_true", help="Kirim face_valid=false")
    p_vis.add_argument("--score", type=float, default=0.62)

    p_st = sub.add_parser("status", help="Publish security/door/status (retain=True)")
    p_st.add_argument("--state", choices=DOOR_STATES, default="ARMED")
    p_st.add_argument("--user", default="none")
    p_st.add_argument("--door-open", action="store_true")

    p_al = sub.add_parser("alert", help="Publish security/door/alert")
    p_al.add_argument("--type", choices=tuple(ALERT_DETAILS), required=True)

    p_cmd = sub.add_parser("cmd", help="Publish security/hub/command")
    p_cmd.add_argument("--cmd", choices=HUB_COMMANDS, required=True)

    p_hb = sub.add_parser("heartbeat", help="Kirim heartbeat tiap 2 detik hingga Ctrl+C")
    p_hb.add_argument("--state", choices=DOOR_STATES, default="ARMED")

    p_sc = sub.add_parser("scenario", help="Jalankan skenario uji otomatis")
    p_sc.add_argument(
        "--name",
        choices=("door_mfa", "hub_intrusion", "hub_bruteforce", "hub_sabotage"),
        required=True,
    )
    p_sc.add_argument("--user", default="andi")

    sub.add_parser("monitor", help="Pantau semua pesan MQTT pada topik security/#")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    sim = SimulatorClient(broker=args.broker, port=args.port)
    try:
        sim.connect()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        if args.mode == "vision":
            sim.publish_contract(
                TOPIC_VISION_RESULT,
                build_vision_payload(
                    user=args.user,
                    face_valid=not args.invalid,
                    score=0.18 if args.invalid else args.score,
                ),
            )
        elif args.mode == "status":
            sim.publish_contract(
                TOPIC_DOOR_STATUS,
                build_door_status_payload(args.state, args.user, args.door_open),
            )
        elif args.mode == "alert":
            sim.publish_contract(TOPIC_DOOR_ALERT, build_door_alert_payload(args.type))
        elif args.mode == "cmd":
            sim.publish_contract(TOPIC_HUB_COMMAND, build_hub_command_payload(args.cmd))
        elif args.mode == "heartbeat":
            sim.monitor_enabled = True
            sim.start_heartbeat(args.state)
            print("Tekan Ctrl+C untuk menghentikan heartbeat...")
            while True:
                time.sleep(0.5)
        elif args.mode == "scenario":
            sim.monitor_enabled = True
            run_scenario(sim, args.name, args.user)
        elif args.mode == "monitor":
            sim.monitor_enabled = True
            print("Memantau security/# ... Tekan Ctrl+C untuk berhenti.")
            while True:
                time.sleep(0.5)
        else:
            sim.monitor_enabled = True
            interactive_loop(sim)
    except KeyboardInterrupt:
        print("\n[INFO] Simulator dihentikan pengguna.")
    finally:
        time.sleep(0.2)
        sim.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
