"""Kontrak topik, enum, timer, dan pembentuk payload MQTT sesuai docs/architecture.md."""

from __future__ import annotations

import json
from typing import Any

# Topik MQTT resmi (docs/architecture.md Seksi 2)
TOPIC_VISION_RESULT = "security/vision/result"
TOPIC_DOOR_STATUS = "security/door/status"
TOPIC_DOOR_ALERT = "security/door/alert"
TOPIC_DOOR_HEARTBEAT = "security/door/heartbeat"
TOPIC_HUB_COMMAND = "security/hub/command"
TOPIC_WILDCARD = "security/#"

ALL_TOPICS = (
    TOPIC_VISION_RESULT,
    TOPIC_DOOR_STATUS,
    TOPIC_DOOR_ALERT,
    TOPIC_DOOR_HEARTBEAT,
    TOPIC_HUB_COMMAND,
)

# Aturan retain wajib: hanya security/door/status yang retain=True
RETAIN_RULES: dict[str, bool] = {
    TOPIC_VISION_RESULT: False,
    TOPIC_DOOR_STATUS: True,
    TOPIC_DOOR_ALERT: False,
    TOPIC_DOOR_HEARTBEAT: False,
    TOPIC_HUB_COMMAND: False,
}

# Enum resmi (case-sensitive)
DOOR_STATES = ("ARMED", "DISARMED", "UNLOCKED", "LOCKOUT", "ALARM")
HUB_COMMANDS = ("ARM", "DISARM", "RESET_ALARM")
ALERT_DETAILS: dict[str, str] = {
    "FORCED_ENTRY": "reed_opened",
    "VIBRATION": "vibration_detected",
    "BRUTE_FORCE": "invalid_attempts_3x",
}

# Parameter waktu terkunci (detik)
HEARTBEAT_INTERVAL_SEC = 2.0
HEARTBEAT_WATCHDOG_SEC = 7.0
AUTO_LOCK_TARGET_SEC = 10.0
LOCKOUT_TARGET_SEC = 30.0
TIMER_TOLERANCE_SEC = 0.5
INTRUSION_MAX_LATENCY_SEC = 2.0
COMMAND_MAX_LATENCY_SEC = 2.0
SABOTAGE_MIN_SEC = 6.0
SABOTAGE_MAX_SEC = 8.0


def encode_json(payload: dict[str, Any]) -> str:
    """Serialize dict ke JSON ringkas sesuai format ESP32 & vision_node."""
    return json.dumps(payload, separators=(",", ":"))


def build_vision_payload(
    user: str,
    face_valid: bool = True,
    score: float = 0.62,
) -> dict[str, Any]:
    """Bangun payload security/vision/result."""
    normalized_user = user.strip().lower().replace(" ", "") or "unknown"
    if not face_valid:
        normalized_user = "unknown"
    return {
        "face_valid": bool(face_valid),
        "user": normalized_user,
        "score": round(float(score), 3),
    }


def build_door_status_payload(
    state: str,
    user: str = "none",
    door_open: bool = False,
) -> dict[str, Any]:
    """Bangun payload security/door/status."""
    if state not in DOOR_STATES:
        raise ValueError(f"State tidak valid: {state}. Pilihan: {DOOR_STATES}")
    return {
        "state": state,
        "user": user.strip().lower().replace(" ", "") or "none",
        "door_open": bool(door_open),
    }


def build_door_alert_payload(alert_type: str) -> dict[str, Any]:
    """Bangun payload security/door/alert untuk 3 tipe alert resmi."""
    if alert_type not in ALERT_DETAILS:
        raise ValueError(
            f"Alert type tidak valid: {alert_type}. Pilihan: {tuple(ALERT_DETAILS)}"
        )
    return {
        "type": alert_type,
        "detail": ALERT_DETAILS[alert_type],
    }


def build_heartbeat_payload(uptime: int, state: str = "ARMED") -> dict[str, Any]:
    """Bangun payload security/door/heartbeat."""
    if state not in DOOR_STATES:
        raise ValueError(f"State tidak valid: {state}. Pilihan: {DOOR_STATES}")
    return {
        "uptime": max(0, int(uptime)),
        "state": state,
    }


def build_hub_command_payload(cmd: str) -> dict[str, Any]:
    """Bangun payload security/hub/command."""
    if cmd not in HUB_COMMANDS:
        raise ValueError(f"Command tidak valid: {cmd}. Pilihan: {HUB_COMMANDS}")
    return {"cmd": cmd}
