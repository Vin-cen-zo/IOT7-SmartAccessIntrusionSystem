"""Unit & integration tests untuk modul Vision Node (docs/architecture.md)."""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import config
from confirmation import ConfirmationTracker, RecognitionResult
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
            self.assertIsNone(tracker.update(res, now_ms=1000.0 + i * 33.0))

        payload = tracker.update(res, now_ms=1200.0)
        self.assertEqual(
            payload,
            {"face_valid": True, "user": "andi", "score": 0.6234},
        )

    def test_no_face_resets_counter_and_never_publishes(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="andi", score=0.55)

        for _ in range(4):
            self.assertIsNone(tracker.update(res, now_ms=1000.0))

        # No face resets streak
        self.assertIsNone(tracker.update(None, now_ms=1050.0))
        self.assertEqual(tracker.consecutive_count, 0)
        self.assertIsNone(tracker.current_label)

        # Must see 5 full frames again
        for _ in range(4):
            self.assertIsNone(tracker.update(res, now_ms=1100.0))
        self.assertIsNotNone(tracker.update(res, now_ms=1200.0))

    def test_label_change_resets_streak(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(face_valid=True, user="andi", score=0.6)
        unknown = RecognitionResult(face_valid=False, user="unknown", score=0.2)

        for _ in range(4):
            self.assertIsNone(tracker.update(andi, now_ms=1000.0))

        # Switch to unknown resets to 1
        self.assertIsNone(tracker.update(unknown, now_ms=1100.0))
        self.assertEqual(tracker.consecutive_count, 1)
        self.assertEqual(tracker.current_label, "unknown")

        for _ in range(3):
            self.assertIsNone(tracker.update(unknown, now_ms=1200.0))

        payload = tracker.update(unknown, now_ms=1300.0)
        self.assertEqual(
            payload,
            {"face_valid": False, "user": "unknown", "score": 0.2},
        )

    def test_cooldown_blocks_publish_until_3000ms_elapsed(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="budi", score=0.51)

        # First publish at t=1000 ms
        for _ in range(4):
            tracker.update(res, now_ms=900.0)
        first = tracker.update(res, now_ms=1000.0)
        self.assertIsNotNone(first)

        # 5 more frames at t=2500 ms (only 1500 ms elapsed) -> blocked
        for _ in range(5):
            self.assertIsNone(tracker.update(res, now_ms=2500.0))

        # At t=4000 ms (3000 ms elapsed) -> allowed
        second = tracker.update(res, now_ms=4000.0)
        self.assertEqual(
            second,
            {"face_valid": True, "user": "budi", "score": 0.51},
        )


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
        self.assertIsNone(recognizer.recognize_frame(blank))


if __name__ == "__main__":
    unittest.main(verbosity=2)
