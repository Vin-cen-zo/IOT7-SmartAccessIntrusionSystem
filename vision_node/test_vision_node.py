"""Unit & integration tests untuk modul Vision Node (docs/architecture.md)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import config
from confirmation import ConfirmationTracker, RecognitionResult
from launcher import get_dataset_summary, resolve_python_executable, save_env_values
from mqtt_client import VisionMqttClient
from recognizer import FaceRecognizer, is_valid_username, select_largest_face


class TestUsernameValidation(unittest.TestCase):
    def test_valid_usernames(self) -> None:
        self.assertTrue(is_valid_username("andi"))
        self.assertTrue(is_valid_username("budi_01"))
        self.assertTrue(is_valid_username("admin-2"))

    def test_invalid_usernames(self) -> None:
        self.assertFalse(is_valid_username("Andi"))
        self.assertFalse(is_valid_username("andi pratama"))
        self.assertFalse(is_valid_username("unknown"))
        self.assertFalse(is_valid_username("none"))
        self.assertFalse(is_valid_username(""))


class TestConfirmationTracker(unittest.TestCase):
    def test_requires_five_consecutive_frames_before_publish(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="andi", score=0.62345)

        for i in range(4):
            self.assertIsNone(tracker.update([res], now_ms=1000.0 + i * 33.0))

        payload = tracker.update([res], now_ms=1200.0)
        self.assertEqual(
            payload,
            {"face_valid": True, "user": "andi", "score": 0.6234},
        )

    def test_no_face_resets_counter_and_never_publishes(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="andi", score=0.55)

        for _ in range(4):
            self.assertIsNone(tracker.update([res], now_ms=1000.0))

        # No face resets streak
        self.assertIsNone(tracker.update([], now_ms=1050.0))
        self.assertEqual(tracker.consecutive_count, 0)
        self.assertIsNone(tracker.current_label)

        # Must see 5 full frames again
        for _ in range(4):
            self.assertIsNone(tracker.update([res], now_ms=1100.0))
        self.assertIsNotNone(tracker.update([res], now_ms=1200.0))

    def test_label_change_resets_streak(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(face_valid=True, user="andi", score=0.6)
        unknown = RecognitionResult(face_valid=False, user="unknown", score=0.2)

        for _ in range(4):
            self.assertIsNone(tracker.update([andi], now_ms=1000.0))

        # Switch to unknown resets to 1
        self.assertIsNone(tracker.update([unknown], now_ms=1100.0))
        self.assertEqual(tracker.consecutive_count, 1)
        self.assertEqual(tracker.current_label, "unknown")

        for _ in range(3):
            self.assertIsNone(tracker.update([unknown], now_ms=1200.0))

        payload = tracker.update([unknown], now_ms=1300.0)
        self.assertEqual(
            payload,
            {"face_valid": False, "user": "unknown", "score": 0.2},
        )

    def test_cooldown_blocks_publish_until_3000ms_elapsed(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="budi", score=0.51)

        # First publish at t=1000 ms
        for _ in range(4):
            tracker.update([res], now_ms=900.0)
        first = tracker.update([res], now_ms=1000.0)
        self.assertIsNotNone(first)

        # 5 more frames at t=2500 ms (only 1500 ms elapsed) -> blocked
        for _ in range(5):
            self.assertIsNone(tracker.update([res], now_ms=2500.0))

        # At t=4000 ms (3000 ms elapsed) -> allowed
        second = tracker.update([res], now_ms=4000.0)
        self.assertEqual(
            second,
            {"face_valid": True, "user": "budi", "score": 0.51},
        )

    def test_multiface_valid_user_not_blocked_by_unknown_bystander(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(
            face_valid=True, user="andi", score=0.61, bbox=(10, 10, 100, 100)
        )
        bystander = RecognitionResult(
            face_valid=False, user="unknown", score=0.22, bbox=(200, 20, 140, 140)
        )

        # Bystander appears alone for 4 frames first
        for i in range(4):
            self.assertIsNone(tracker.update([bystander], now_ms=100.0 + i * 30.0))

        # Frame 5: authorized user enters alongside bystander -> bystander must NOT publish unknown
        self.assertIsNone(tracker.update([bystander, andi], now_ms=300.0))

        # 3 more frames with both present (andi at 4/5)
        for i in range(3):
            self.assertIsNone(
                tracker.update([bystander, andi], now_ms=350.0 + i * 30.0)
            )

        # Frame 9: andi reaches 5/5 -> publishes andi, never unknown
        payload = tracker.update([bystander, andi], now_ms=500.0)
        self.assertEqual(
            payload,
            {"face_valid": True, "user": "andi", "score": 0.61},
        )

    def test_multiface_two_valid_users_picks_highest_score(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(
            face_valid=True, user="andi", score=0.58, bbox=(10, 10, 100, 100)
        )
        budi = RecognitionResult(
            face_valid=True, user="budi", score=0.72, bbox=(150, 10, 90, 90)
        )

        for i in range(4):
            self.assertIsNone(tracker.update([andi, budi], now_ms=1000.0 + i * 30.0))

        # Both reach 5/5 together -> highest score (budi) wins
        payload = tracker.update([andi, budi], now_ms=1200.0)
        self.assertEqual(
            payload,
            {"face_valid": True, "user": "budi", "score": 0.72},
        )

    def test_multiface_all_unknown_publishes_unknown(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        u1 = RecognitionResult(
            face_valid=False, user="unknown", score=0.18, bbox=(10, 10, 80, 80)
        )
        u2 = RecognitionResult(
            face_valid=False, user="unknown", score=0.29, bbox=(120, 10, 90, 90)
        )

        for i in range(4):
            self.assertIsNone(tracker.update([u1, u2], now_ms=1000.0 + i * 30.0))

        payload = tracker.update([u1, u2], now_ms=1200.0)
        self.assertEqual(
            payload,
            {"face_valid": False, "user": "unknown", "score": 0.29},
        )

    def test_multiface_empty_resets_all_streaks(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(face_valid=True, user="andi", score=0.6)
        budi = RecognitionResult(face_valid=True, user="budi", score=0.65)

        for _ in range(3):
            tracker.update([andi, budi], now_ms=1000.0)
        self.assertEqual(tracker.label_counts, {"andi": 3, "budi": 3})

        self.assertIsNone(tracker.update([], now_ms=1100.0))
        self.assertEqual(tracker.label_counts, {})
        self.assertIsNone(tracker.current_label)
        self.assertEqual(tracker.consecutive_count, 0)


class TestMqttContract(unittest.TestCase):
    def test_publish_uses_qos0_and_retain_false(self) -> None:
        with patch("mqtt_client.mqtt.Client") as mock_client_cls:
            mock_instance = MagicMock()
            mock_info = MagicMock()
            mock_info.rc = 0
            mock_instance.publish.return_value = mock_info
            mock_client_cls.return_value = mock_instance

            client = VisionMqttClient(broker_ip="127.0.0.1", broker_port=1883)
            client._connected.set()

            payload = {"face_valid": True, "user": "andi", "score": 0.62}
            ok = client.publish_result(payload)

            self.assertTrue(ok)
            mock_instance.publish.assert_called_once_with(
                "security/vision/result",
                payload=json.dumps(payload, separators=(",", ":")),
                qos=0,
                retain=False,
            )


class TestFaceSelectionAndModels(unittest.TestCase):
    def test_select_largest_face(self) -> None:
        faces = np.array(
            [
                [10, 10, 50, 50],
                [100, 100, 120, 140],
                [200, 200, 30, 30],
            ],
            dtype=np.float32,
        )
        largest = select_largest_face(faces)
        self.assertIsNotNone(largest)
        self.assertEqual(int(largest[2]), 120)

    def test_onnx_models_load_and_run_on_blank_frame(self) -> None:
        if not (config.YUNET_MODEL_PATH.is_file() and config.SFACE_MODEL_PATH.is_file()):
            self.skipTest("Model ONNX belum diunduh")

        recognizer = FaceRecognizer(
            yunet_model_path=config.YUNET_MODEL_PATH,
            sface_model_path=config.SFACE_MODEL_PATH,
            dataset_dir=config.DATASET_DIR,
            cosine_threshold=config.SFACE_COSINE_THRESHOLD,
        )
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        self.assertEqual(recognizer.recognize_faces(blank), [])


class TestLauncherHelpers(unittest.TestCase):
    def test_get_dataset_summary_counts_valid_user_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "andi").mkdir()
            (root / "andi" / "01.jpg").write_bytes(b"fake")
            (root / "andi" / "02.png").write_bytes(b"fake")
            (root / "andi" / "notes.txt").write_text("ignore", encoding="utf-8")
            (root / "Invalid Name").mkdir()
            (root / "Invalid Name" / "01.jpg").write_bytes(b"fake")

            summary = get_dataset_summary(root)
            self.assertEqual(summary, {"andi": 2})

    def test_save_env_values_writes_expected_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            save_env_values(env_path, "192.168.43.100", "1883", "0", "0.363")
            text = env_path.read_text(encoding="utf-8")
            self.assertIn("MQTT_BROKER_IP=192.168.43.100", text)
            self.assertIn("MQTT_BROKER_PORT=1883", text)
            self.assertIn("VIDEO_SOURCE=0", text)
            self.assertIn("SFACE_COSINE_THRESHOLD=0.363", text)

    def test_resolve_python_executable_prefers_local_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_py = root / ".venv" / "Scripts" / "python.exe"
            fake_py.parent.mkdir(parents=True)
            fake_py.write_bytes(b"")
            self.assertEqual(resolve_python_executable(root), str(fake_py))


if __name__ == "__main__":
    unittest.main(verbosity=2)
