"""Unit & integration tests untuk modul Vision Node (docs/architecture.md)."""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

import config
from confirmation import ConfirmationTracker, RecognitionResult
from image_source import (
    FallbackImageSource,
    FileImageSource,
    HttpPushSource,
    HttpSnapshotSource,
    ImageSource,
    MjpegStreamSource,
    WebcamSource,
    create_image_source,
    parse_source_specs,
)
from imagekit_uploader import (
    ImageKitUploader,
    UploadEventGate,
    UploadResult,
    parse_upload_triggers,
)
from launcher import get_dataset_summary, resolve_python_executable, save_env_values
from main import (
    SourcePipeline,
    annotate_event_frame,
    compose_grid,
    make_blynk_on_result_callback,
    update_blynk_image_gallery,
)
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
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000, source_id="cam_1")
        res = RecognitionResult(face_valid=True, user="andi", score=0.62345)

        for i in range(4):
            self.assertEqual(tracker.update([res], now_ms=1000.0 + i * 33.0), [])

        payloads = tracker.update([res], now_ms=1200.0)
        self.assertEqual(
            payloads,
            [{"face_valid": True, "user": "andi", "score": 0.6234, "source": "cam_1"}],
        )

    def test_no_face_resets_counter_and_never_publishes(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="andi", score=0.55)

        for _ in range(4):
            self.assertEqual(tracker.update([res], now_ms=1000.0), [])

        self.assertEqual(tracker.update([], now_ms=1050.0), [])
        self.assertEqual(tracker.consecutive_count, 0)
        self.assertIsNone(tracker.current_label)

        for _ in range(4):
            self.assertEqual(tracker.update([res], now_ms=1100.0), [])
        self.assertEqual(len(tracker.update([res], now_ms=1200.0)), 1)

    def test_label_change_resets_streak(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(face_valid=True, user="andi", score=0.6)
        unknown = RecognitionResult(face_valid=False, user="unknown", score=0.2)

        for _ in range(4):
            self.assertEqual(tracker.update([andi], now_ms=1000.0), [])

        self.assertEqual(tracker.update([unknown], now_ms=1100.0), [])
        self.assertEqual(tracker.consecutive_count, 1)
        self.assertEqual(tracker.current_label, "unknown")

        for _ in range(3):
            self.assertEqual(tracker.update([unknown], now_ms=1200.0), [])

        payloads = tracker.update([unknown], now_ms=1300.0)
        self.assertEqual(
            payloads,
            [{"face_valid": False, "user": "unknown", "score": 0.2}],
        )

    def test_cooldown_blocks_same_user_until_3000ms_elapsed(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        res = RecognitionResult(face_valid=True, user="budi", score=0.51)

        for _ in range(4):
            tracker.update([res], now_ms=900.0)
        first = tracker.update([res], now_ms=1000.0)
        self.assertEqual(len(first), 1)

        for _ in range(5):
            self.assertEqual(tracker.update([res], now_ms=2500.0), [])

        second = tracker.update([res], now_ms=4000.0)
        self.assertEqual(
            second,
            [{"face_valid": True, "user": "budi", "score": 0.51}],
        )

    def test_multiface_valid_user_not_blocked_by_unknown_bystander(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000, source_id="front")
        andi = RecognitionResult(
            face_valid=True, user="andi", score=0.61, bbox=(10, 10, 100, 100)
        )
        bystander = RecognitionResult(
            face_valid=False, user="unknown", score=0.22, bbox=(200, 20, 140, 140)
        )

        for i in range(4):
            self.assertEqual(tracker.update([bystander], now_ms=100.0 + i * 30.0), [])

        self.assertEqual(tracker.update([bystander, andi], now_ms=300.0), [])

        for i in range(3):
            self.assertEqual(
                tracker.update([bystander, andi], now_ms=350.0 + i * 30.0), []
            )

        payloads = tracker.update([bystander, andi], now_ms=500.0)
        self.assertEqual(
            payloads,
            [{"face_valid": True, "user": "andi", "score": 0.61, "source": "front"}],
        )

    def test_multiface_two_valid_users_emit_both_results_sorted_by_score(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000, source_id="lobby")
        andi = RecognitionResult(
            face_valid=True, user="andi", score=0.58, bbox=(10, 10, 100, 100)
        )
        budi = RecognitionResult(
            face_valid=True, user="budi", score=0.72, bbox=(150, 10, 90, 90)
        )

        for i in range(4):
            self.assertEqual(tracker.update([andi, budi], now_ms=1000.0 + i * 30.0), [])

        payloads = tracker.update([andi, budi], now_ms=1200.0)
        self.assertEqual(
            payloads,
            [
                {"face_valid": True, "user": "budi", "score": 0.72, "source": "lobby"},
                {"face_valid": True, "user": "andi", "score": 0.58, "source": "lobby"},
            ],
        )

    def test_per_label_cooldown_allows_second_user_while_first_cooling_down(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000, source_id="cam_1")
        andi = RecognitionResult(face_valid=True, user="andi", score=0.65)
        budi = RecognitionResult(face_valid=True, user="budi", score=0.70)

        # andi confirms at t=1000 ms (budi enters on frame 3)
        for i in range(2):
            self.assertEqual(tracker.update([andi], now_ms=800.0 + i * 30.0), [])
        for i in range(2):
            self.assertEqual(tracker.update([andi, budi], now_ms=900.0 + i * 30.0), [])
        first = tracker.update([andi, budi], now_ms=1000.0)
        self.assertEqual([p["user"] for p in first], ["andi"])

        # 2 frames later (t=1100 ms, still within andi's 3000 ms cooldown) -> budi hits 5/5 and publishes!
        self.assertEqual(tracker.update([andi, budi], now_ms=1050.0), [])
        second = tracker.update([andi, budi], now_ms=1100.0)
        self.assertEqual([p["user"] for p in second], ["budi"])

    def test_multiface_all_unknown_publishes_unknown(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        u1 = RecognitionResult(
            face_valid=False, user="unknown", score=0.18, bbox=(10, 10, 80, 80)
        )
        u2 = RecognitionResult(
            face_valid=False, user="unknown", score=0.29, bbox=(120, 10, 90, 90)
        )

        for i in range(4):
            self.assertEqual(tracker.update([u1, u2], now_ms=1000.0 + i * 30.0), [])

        payloads = tracker.update([u1, u2], now_ms=1200.0)
        self.assertEqual(
            payloads,
            [{"face_valid": False, "user": "unknown", "score": 0.29}],
        )

    def test_multiface_empty_resets_all_streaks(self) -> None:
        tracker = ConfirmationTracker(confirm_frames=5, cooldown_ms=3000)
        andi = RecognitionResult(face_valid=True, user="andi", score=0.6)
        budi = RecognitionResult(face_valid=True, user="budi", score=0.65)

        for _ in range(3):
            tracker.update([andi, budi], now_ms=1000.0)
        self.assertEqual(tracker.label_counts, {"andi": 3, "budi": 3})

        self.assertEqual(tracker.update([], now_ms=1100.0), [])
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

            payload = {"face_valid": True, "user": "andi", "score": 0.62, "source": "front"}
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
            save_env_values(env_path, "192.168.43.100", "1883", "front=0,side=http://ip/capture", "0.363")
            text = env_path.read_text(encoding="utf-8")
            self.assertIn("MQTT_BROKER_IP=192.168.43.100", text)
            self.assertIn("MQTT_BROKER_PORT=1883", text)
            self.assertIn("IMAGE_SOURCES=front=0,side=http://ip/capture", text)
            self.assertIn("SFACE_COSINE_THRESHOLD=0.363", text)

    def test_resolve_python_executable_prefers_local_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_py = root / ".venv" / "Scripts" / "python.exe"
            fake_py.parent.mkdir(parents=True)
            fake_py.write_bytes(b"")
            self.assertEqual(resolve_python_executable(root), str(fake_py))


def _make_sample_jpeg(width: int = 64, height: int = 48) -> bytes:
    img = np.full((height, width, 3), (40, 120, 200), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


class _DummySource(ImageSource):
    def __init__(self, label_text: str, frames: list, open_ok: bool = True) -> None:
        self._label = label_text
        self._frames = list(frames)
        self._open_ok = open_ok
        self.closed = False

    @property
    def label(self) -> str:
        return self._label

    def open(self) -> bool:
        return self._open_ok

    def read(self):
        return self._frames.pop(0) if self._frames else None

    def close(self) -> None:
        self.closed = True


class TestImageSources(unittest.TestCase):
    def test_factory_parses_all_supported_specs(self) -> None:
        self.assertIsInstance(create_image_source(0), WebcamSource)
        self.assertIsInstance(create_image_source("webcam:1"), WebcamSource)
        self.assertIsInstance(
            create_image_source("http://192.168.43.120:81/stream"), MjpegStreamSource
        )
        self.assertIsInstance(
            create_image_source("mjpeg:http://192.168.43.120/video"), MjpegStreamSource
        )
        self.assertIsInstance(
            create_image_source("http://192.168.43.120/capture"), HttpSnapshotSource
        )
        self.assertIsInstance(
            create_image_source("snapshot:http://192.168.43.120/cam"), HttpSnapshotSource
        )
        self.assertIsInstance(
            create_image_source("http-push://127.0.0.1:8080/frame"), HttpPushSource
        )
        self.assertIsInstance(create_image_source("push:9090"), HttpPushSource)
        self.assertIsInstance(create_image_source("file:dataset/andi"), FileImageSource)

    def test_parse_source_specs_handles_multi_named_and_query_urls(self) -> None:
        parsed = parse_source_specs(
            [
                "front=http://192.168.43.120:81/stream,http://192.168.43.121/capture?res=vga",
                "front=0",
            ]
        )
        self.assertEqual(
            parsed,
            [
                ("front", "http://192.168.43.120:81/stream"),
                ("cam_1", "http://192.168.43.121/capture?res=vga"),
                ("front_2", "0"),
            ],
        )

    def test_file_image_source_reads_directory(self) -> None:
        jpg = _make_sample_jpeg(80, 60)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.jpg").write_bytes(jpg)
            (root / "b.jpg").write_bytes(jpg)

            with FileImageSource(root, loop=False) as src:
                f1 = src.read()
                f2 = src.read()
                f3 = src.read()
                self.assertIsNotNone(f1)
                self.assertEqual(f1.shape, (60, 80, 3))
                self.assertIsNotNone(f2)
                self.assertIsNone(f3)

    def test_http_snapshot_source_fetches_jpeg(self) -> None:
        jpg = _make_sample_jpeg(64, 48)

        class SnapshotHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)

            def log_message(self, format: str, *args) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), SnapshotHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            src = HttpSnapshotSource(f"http://127.0.0.1:{port}/capture", poll_interval_ms=0)
            self.assertTrue(src.open())
            frame = src.read()
            src.close()
            self.assertIsNotNone(frame)
            self.assertEqual(frame.shape, (48, 64, 3))
        finally:
            server.shutdown()
            server.server_close()

    def test_mjpeg_stream_source_parses_multipart_frames(self) -> None:
        jpg = _make_sample_jpeg(64, 48)

        class MjpegHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                for _ in range(3):
                    part = (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n"
                        + jpg
                        + b"\r\n"
                    )
                    self.wfile.write(part)
                    self.wfile.flush()

            def log_message(self, format: str, *args) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MjpegHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            src = MjpegStreamSource(f"http://127.0.0.1:{port}/stream", timeout_sec=2.0)
            self.assertTrue(src.open())
            frame = src.read()
            src.close()
            self.assertIsNotNone(frame)
            self.assertEqual(frame.shape, (48, 64, 3))
        finally:
            server.shutdown()
            server.server_close()

    def test_http_push_source_receives_posted_jpeg(self) -> None:
        jpg = _make_sample_jpeg(72, 54)
        src = HttpPushSource(host="127.0.0.1", port=0, path="/frame", wait_timeout_sec=1.0)
        self.assertTrue(src.open())
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{src.bound_port}/frame",
                data=jpg,
                headers={"Content-Type": "image/jpeg"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                self.assertEqual(resp.status, 200)

            frame = src.read()
            self.assertIsNotNone(frame)
            self.assertEqual(frame.shape, (54, 72, 3))
        finally:
            src.close()

    def test_fallback_image_source_switches_when_primary_fails(self) -> None:
        fallback_frame = np.zeros((32, 32, 3), dtype=np.uint8)
        primary = _DummySource("PRIMARY", frames=[], open_ok=False)
        fallback = _DummySource("FALLBACK", frames=[fallback_frame], open_ok=True)

        wrapped = FallbackImageSource(
            primary=primary,
            fallback=fallback,
            max_consecutive_failures=1,
            reconnect_delay_sec=0.0,
        )
        self.assertTrue(wrapped.open())
        self.assertEqual(wrapped.label, "FALLBACK")
        frame = wrapped.read()
        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (32, 32, 3))
        wrapped.close()


class TestMultiSourcePipelineAndGrid(unittest.TestCase):
    def test_compose_grid_dimensions(self) -> None:
        t = np.zeros((100, 160, 3), dtype=np.uint8)
        self.assertEqual(compose_grid([t], 320, 180).shape, (100, 160, 3))
        self.assertEqual(compose_grid([t, t], 320, 180).shape, (180, 640, 3))
        self.assertEqual(compose_grid([t, t, t], 320, 180).shape, (360, 640, 3))
        self.assertEqual(compose_grid([t, t, t, t], 320, 180).shape, (360, 640, 3))

    def test_two_source_pipelines_run_concurrently_and_independently(self) -> None:
        f_front = np.full((40, 50, 3), 10, dtype=np.uint8)
        f_side = np.full((40, 50, 3), 200, dtype=np.uint8)

        p1 = SourcePipeline(
            source_id="front",
            image_source=_DummySource("FRONT", frames=[f_front]),
            tracker=ConfirmationTracker(confirm_frames=1, cooldown_ms=0, source_id="front"),
        )
        p2 = SourcePipeline(
            source_id="side",
            image_source=_DummySource("SIDE", frames=[f_side]),
            tracker=ConfirmationTracker(confirm_frames=1, cooldown_ms=0, source_id="side"),
        )
        self.assertTrue(p1.start())
        self.assertTrue(p2.start())
        try:
            deadline = time.monotonic() + 1.0
            got1 = got2 = None
            while time.monotonic() < deadline and (got1 is None or got2 is None):
                if got1 is None:
                    got1 = p1.take_latest_frame()
                if got2 is None:
                    got2 = p2.take_latest_frame()
                time.sleep(0.01)

            self.assertIsNotNone(got1)
            self.assertIsNotNone(got2)
            self.assertEqual(int(got1[0, 0, 0]), 10)
            self.assertEqual(int(got2[0, 0, 0]), 200)

            res1 = p1.tracker.update([RecognitionResult(True, "andi", 0.61)], now_ms=1000.0)
            res2 = p2.tracker.update([RecognitionResult(True, "budi", 0.74)], now_ms=1000.0)
            self.assertEqual(res1[0]["source"], "front")
            self.assertEqual(res2[0]["source"], "side")
        finally:
            p1.stop()
            p2.stop()


class TestImageKitUploaderAndAlerts(unittest.TestCase):
    def test_parse_upload_triggers(self) -> None:
        self.assertEqual(parse_upload_triggers("all"), {"valid", "unknown", "alert"})
        self.assertEqual(parse_upload_triggers("none"), set())
        self.assertEqual(parse_upload_triggers("unknown,alert"), {"unknown", "alert"})

    def test_annotate_event_frame_does_not_mutate_input_and_draws_banner(self) -> None:
        raw = np.zeros((120, 240, 3), dtype=np.uint8)
        res = RecognitionResult(
            face_valid=True,
            user="andi",
            score=0.67,
            bbox=(40, 50, 60, 60),
            landmarks=((55, 70), (85, 70), (70, 82), (60, 95), (80, 95)),
        )
        annotated = annotate_event_frame(
            frame=raw,
            results=[res],
            source_id="front",
            event_title="FACE_VALID: andi (0.67)",
            banner_color=(0, 140, 0),
        )
        # Input frame untouched
        self.assertEqual(int(raw.sum()), 0)
        # Annotated frame has top banner + drawings
        self.assertEqual(annotated.shape, raw.shape)
        self.assertGreater(int(annotated.sum()), 0)
        self.assertEqual(tuple(int(c) for c in annotated[0, 0]), (0, 140, 0))

    def test_async_imagekit_upload_sends_basic_auth_and_multipart_jpeg(self) -> None:
        received = {}
        done = threading.Event()

        class MockImageKitHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                received["auth"] = self.headers.get("Authorization", "")
                received["content_type"] = self.headers.get("Content-Type", "")
                received["body"] = self.rfile.read(length).decode("utf-8", errors="replace")

                resp = json.dumps(
                    {
                        "fileId": "ik_test_123",
                        "url": "https://ik.imagekit.io/demo/smart-access/events/test.jpg",
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            def log_message(self, format: str, *args) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MockImageKitHandler)
        port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        results: list[UploadResult] = []

        def on_res(r: UploadResult) -> None:
            results.append(r)
            done.set()

        uploader = ImageKitUploader(
            private_key="private_secret_key",
            upload_url=f"http://127.0.0.1:{port}/api/v1/files/upload",
            folder="/smart-access/events",
            upload_on="unknown,alert",
            retention_hours=0.0,
            timeout_sec=3.0,
            on_result=on_res,
        )
        uploader.start()
        try:
            frame = np.full((64, 96, 3), (30, 60, 180), dtype=np.uint8)
            # "valid" is filtered out by upload_on="unknown,alert"
            self.assertFalse(uploader.enqueue(frame, "valid", "andi", "front"))
            # "alert" is accepted and uploaded asynchronously
            self.assertTrue(
                uploader.enqueue(
                    frame, "alert", "FORCED_ENTRY", "front", tags=("reed_opened",)
                )
            )
            self.assertTrue(done.wait(timeout=3.0))

            expected_auth = "Basic " + base64.b64encode(b"private_secret_key:").decode("ascii")
            self.assertEqual(received["auth"], expected_auth)
            self.assertIn("multipart/form-data; boundary=", received["content_type"])
            self.assertIn('name="folder"\r\n\r\n/smart-access/events', received["body"])
            self.assertIn("data:image/jpeg;base64,", received["body"])
            self.assertIn("FORCED_ENTRY", received["body"])
            self.assertIn("reed_opened", received["body"])

            self.assertEqual(len(results), 1)
            self.assertTrue(results[0].ok)
            self.assertEqual(results[0].file_id, "ik_test_123")
        finally:
            uploader.stop()
            server.shutdown()
            server.server_close()

    def test_mqtt_client_dispatches_door_alert_callback(self) -> None:
        alerts = []
        with patch("mqtt_client.mqtt.Client"):
            client = VisionMqttClient(
                broker_ip="127.0.0.1",
                on_door_alert=lambda t, d: alerts.append((t, d)),
            )
            fake_msg = MagicMock()
            fake_msg.topic = "security/door/alert"
            fake_msg.payload = b'{"type":"FORCED_ENTRY","detail":"reed_opened"}'
            client._on_message(None, None, fake_msg)

        self.assertEqual(alerts, [("FORCED_ENTRY", "reed_opened")])

    def test_upload_event_gate_first_seen_movement_and_absence(self) -> None:
        gate = UploadEventGate(
            min_upload_interval_sec=15.0,
            presence_timeout_sec=30.0,
            movement_threshold=0.15,
            area_change_threshold=0.35,
        )
        shape = (480, 640, 3)

        # 1. First time detected -> triggers first_seen
        self.assertEqual(
            gate.should_trigger("andi", (100, 100, 100, 100), shape, now_sec=100.0),
            "first_seen",
        )

        # 2. Person stays still for 20s -> never re-triggers
        self.assertIsNone(
            gate.should_trigger("andi", (105, 102, 100, 100), shape, now_sec=105.0)
        )
        self.assertIsNone(
            gate.should_trigger("andi", (108, 104, 100, 100), shape, now_sec=120.0)
        )

        # 3. Significant movement BEFORE 15s since last upload -> suppressed
        # (Use a second label to test interval enforcement cleanly)
        self.assertEqual(
            gate.should_trigger("budi", (50, 50, 100, 100), shape, now_sec=100.0),
            "first_seen",
        )
        self.assertIsNone(
            gate.should_trigger("budi", (350, 250, 100, 100), shape, now_sec=110.0)
        )

        # 4. Significant movement AFTER 15s -> triggers movement
        self.assertEqual(
            gate.should_trigger("andi", (350, 220, 100, 100), shape, now_sec=125.0),
            "movement",
        )

        # 5. Person absent >= 30s then returns -> triggers first_seen again
        self.assertEqual(
            gate.should_trigger("andi", (350, 220, 100, 100), shape, now_sec=160.0),
            "first_seen",
        )

    def test_cleanup_old_files_deletes_only_expired_images(self) -> None:
        deleted_batches = []
        auth_headers = []

        class MockImageKitApiHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                auth_headers.append(self.headers.get("Authorization", ""))
                files = [
                    {
                        "fileId": "old_1",
                        "name": "old_1.jpg",
                        "createdAt": "2026-12-01T00:00:00.000Z",
                    },
                    {
                        "fileId": "old_2",
                        "name": "old_2.jpg",
                        "createdAt": "2026-12-01T08:00:00.000Z",
                    },
                    {
                        "fileId": "fresh_1",
                        "name": "fresh_1.jpg",
                        "createdAt": "2026-12-02T09:00:00.000Z",
                    },
                ]
                body = json.dumps(files).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                auth_headers.append(self.headers.get("Authorization", ""))
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                deleted_batches.append(payload.get("fileIds", []))
                body = json.dumps({"successfullyDeletedFileIds": payload.get("fileIds", [])}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MockImageKitApiHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            uploader = ImageKitUploader(
                private_key="private_secret_key",
                api_url=f"http://127.0.0.1:{port}/v1",
                folder="/smart-access/events",
                retention_hours=24.0,
                timeout_sec=3.0,
            )
            now_utc = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
            deleted = uploader.cleanup_old_files(now_utc=now_utc)

            self.assertEqual(deleted, 2)
            self.assertEqual(deleted_batches, [["old_1", "old_2"]])
            expected_auth = "Basic " + base64.b64encode(b"private_secret_key:").decode("ascii")
            self.assertEqual(auth_headers, [expected_auth, expected_auth])

            # Disabled retention (<= 0) does nothing
            disabled = ImageKitUploader(
                private_key="private_secret_key",
                api_url=f"http://127.0.0.1:{port}/v1",
                retention_hours=0.0,
            )
            self.assertEqual(disabled.cleanup_old_files(now_utc=now_utc), 0)
        finally:
            server.shutdown()
            server.server_close()


class TestBlynkImageGalleryCallback(unittest.TestCase):
    def test_callback_updates_blynk_property_and_value_when_token_set(self) -> None:
        requested_paths: list[str] = []

        class MockBlynkHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                requested_paths.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MockBlynkHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            callback = make_blynk_on_result_callback(
                auth_token="test_blynk_token",
                api_base_url=f"http://127.0.0.1:{port}/external/api",
                pin="v5",
                timeout_sec=3.0,
            )
            image_url = "https://ik.imagekit.io/demo/smart-access/events/2026_test.jpg?updatedAt=123&a=b"
            callback(
                UploadResult(
                    ok=True,
                    file_name="2026_test.jpg",
                    url=image_url,
                    file_id="ik_1",
                )
            )

            self.assertEqual(len(requested_paths), 2)
            parsed_prop = urllib.parse.urlparse(requested_paths[0])
            self.assertEqual(parsed_prop.path, "/external/api/update/property")
            self.assertEqual(
                urllib.parse.parse_qs(parsed_prop.query),
                {
                    "token": ["test_blynk_token"],
                    "pin": ["v5"],
                    "urls": [image_url],
                },
            )

            parsed_val = urllib.parse.urlparse(requested_paths[1])
            self.assertEqual(parsed_val.path, "/external/api/update")
            self.assertEqual(
                urllib.parse.parse_qs(parsed_val.query),
                {
                    "token": ["test_blynk_token"],
                    "v5": ["1"],
                },
            )
        finally:
            server.shutdown()
            server.server_close()

    def test_callback_skips_safely_when_token_empty_or_upload_failed(self) -> None:
        with patch("main.urllib.request.urlopen") as mock_urlopen:
            # Token kosong -> skip tanpa request
            cb_empty = make_blynk_on_result_callback(auth_token="")
            cb_empty(
                UploadResult(
                    ok=True,
                    file_name="ok.jpg",
                    url="https://ik.imagekit.io/demo/ok.jpg",
                )
            )

            # Upload gagal atau URL kosong -> skip tanpa request
            cb_valid = make_blynk_on_result_callback(auth_token="valid_token")
            cb_valid(UploadResult(ok=False, file_name="fail.jpg", error="HTTP 500"))
            cb_valid(UploadResult(ok=True, file_name="no_url.jpg", url=None))
            cb_valid(UploadResult(ok=True, file_name="blank_url.jpg", url="   "))

            mock_urlopen.assert_not_called()

    def test_update_handles_network_error_without_raising(self) -> None:
        with patch(
            "main.urllib.request.urlopen",
            side_effect=OSError("simulated network failure"),
        ):
            ok = update_blynk_image_gallery(
                image_url="https://ik.imagekit.io/demo/fail.jpg",
                auth_token="valid_token",
                api_base_url="https://blynk.cloud/external/api",
                pin="v5",
                timeout_sec=2.0,
            )
            self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
