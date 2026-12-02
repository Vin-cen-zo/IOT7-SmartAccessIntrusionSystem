"""Unit tests untuk kontrak payload MQTT dan logika LatencyTracker (AC #2-#6)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import latency_logger
import mqtt_contract
import mqtt_simulator


class ContractTests(unittest.TestCase):
    def test_retain_rules_match_architecture_spec(self) -> None:
        self.assertTrue(mqtt_contract.RETAIN_RULES[mqtt_contract.TOPIC_DOOR_STATUS])
        for topic in (
            mqtt_contract.TOPIC_VISION_RESULT,
            mqtt_contract.TOPIC_DOOR_ALERT,
            mqtt_contract.TOPIC_DOOR_HEARTBEAT,
            mqtt_contract.TOPIC_HUB_COMMAND,
        ):
            self.assertFalse(mqtt_contract.RETAIN_RULES[topic])

    def test_payload_builders(self) -> None:
        vis = mqtt_contract.build_vision_payload(" Andi ", face_valid=True, score=0.625)
        self.assertEqual(vis, {"face_valid": True, "user": "andi", "score": 0.625})

        unk = mqtt_contract.build_vision_payload("andi", face_valid=False, score=0.1)
        self.assertEqual(unk["user"], "unknown")
        self.assertFalse(unk["face_valid"])

        alert = mqtt_contract.build_door_alert_payload("FORCED_ENTRY")
        self.assertEqual(alert, {"type": "FORCED_ENTRY", "detail": "reed_opened"})

        status = mqtt_contract.build_door_status_payload("UNLOCKED", "andi", True)
        self.assertEqual(status, {"state": "UNLOCKED", "user": "andi", "door_open": True})

        hb = mqtt_contract.build_heartbeat_payload(120, "ARMED")
        self.assertEqual(hb, {"uptime": 120, "state": "ARMED"})

        cmd = mqtt_contract.build_hub_command_payload("RESET_ALARM")
        self.assertEqual(cmd, {"cmd": "RESET_ALARM"})

    def test_simulator_cli_parser(self) -> None:
        parser = mqtt_simulator.build_arg_parser()
        args = parser.parse_args(["--broker", "192.168.43.100", "scenario", "--name", "hub_sabotage"])
        self.assertEqual(args.broker, "192.168.43.100")
        self.assertEqual(args.mode, "scenario")
        self.assertEqual(args.name, "hub_sabotage")


class LatencyTrackerTests(unittest.TestCase):
    def test_auto_lock_ac3_and_disarm_override(self) -> None:
        tracker = latency_logger.LatencyTracker()
        tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "UNLOCKED", "user": "andi", "door_open": False}),
            now=10.0,
        )
        rows = tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "ARMED", "user": "none", "door_open": False}),
            now=20.1,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].ac_id, "AC #3")
        self.assertTrue(rows[0].passed)
        self.assertAlmostEqual(rows[0].measured_sec, 10.1)

        # Edge case DISARM saat UNLOCKED tidak boleh mencatat auto_lock
        tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "UNLOCKED", "user": "andi", "door_open": False}),
            now=30.0,
        )
        rows_disarm = tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "DISARMED", "user": "none", "door_open": False}),
            now=33.0,
        )
        self.assertEqual(rows_disarm, [])

    def test_lockout_ac2(self) -> None:
        tracker = latency_logger.LatencyTracker()
        tracker.process_message(
            mqtt_contract.TOPIC_DOOR_ALERT,
            json.dumps({"type": "BRUTE_FORCE", "detail": "invalid_attempts_3x"}),
            now=100.0,
        )
        rows = tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "ARMED", "user": "none", "door_open": False}),
            now=130.2,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].ac_id, "AC #2")
        self.assertTrue(rows[0].passed)

    def test_intrusion_ac4_and_sabotage_ac5_and_cmd_ac6(self) -> None:
        tracker = latency_logger.LatencyTracker()
        tracker.mark_intrusion_trigger(now=50.0)
        rows_ac4 = tracker.process_message(
            mqtt_contract.TOPIC_DOOR_ALERT,
            json.dumps({"type": "FORCED_ENTRY", "detail": "reed_opened"}),
            now=50.45,
        )
        self.assertEqual(len(rows_ac4), 1)
        self.assertEqual(rows_ac4[0].ac_id, "AC #4")
        self.assertTrue(rows_ac4[0].passed)

        tracker.process_message(
            mqtt_contract.TOPIC_DOOR_HEARTBEAT,
            json.dumps({"uptime": 10, "state": "ARMED"}),
            now=60.0,
        )
        self.assertIsNone(tracker.check_heartbeat_timeout(now=65.0))
        row_ac5 = tracker.check_heartbeat_timeout(now=67.05)
        self.assertIsNotNone(row_ac5)
        assert row_ac5 is not None
        self.assertEqual(row_ac5.ac_id, "AC #5")
        self.assertTrue(row_ac5.passed)

        tracker.process_message(
            mqtt_contract.TOPIC_HUB_COMMAND,
            json.dumps({"cmd": "RESET_ALARM"}),
            now=80.0,
        )
        rows_ac6 = tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "ARMED", "user": "none", "door_open": False}),
            now=80.35,
        )
        self.assertEqual(len(rows_ac6), 1)
        self.assertEqual(rows_ac6[0].ac_id, "AC #6")
        self.assertTrue(rows_ac6[0].passed)

    def test_csv_export(self) -> None:
        tracker = latency_logger.LatencyTracker()
        tracker.process_message(
            mqtt_contract.TOPIC_HUB_COMMAND,
            json.dumps({"cmd": "DISARM"}),
            now=1.0,
        )
        tracker.process_message(
            mqtt_contract.TOPIC_DOOR_STATUS,
            json.dumps({"state": "DISARMED", "user": "none", "door_open": False}),
            now=1.25,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "out.csv"
            latency_logger.write_csv_rows(csv_path, tracker.rows)
            with csv_path.open(encoding="utf-8") as handle:
                lines = list(csv.reader(handle))
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[1][1], "AC #6")
            self.assertEqual(lines[1][5], "True")


if __name__ == "__main__":
    unittest.main()
