"""Utilitas perekaman dataset wajah user (3-5 foto jelas per user)."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

import config
from image_source import create_image_source
from recognizer import is_valid_username, select_largest_face


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rekam 3-5 foto wajah user ke vision_node/dataset/<username>/"
    )
    parser.add_argument(
        "--user",
        required=True,
        help="Nama user lowercase ASCII tanpa spasi (harus sama dengan include/config.h)",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=5,
        help="Jumlah foto yang akan diambil (rekomendasi: 3-5, default: 5)",
    )
    parser.add_argument(
        "--source",
        type=str,
        default=str(config.IMAGE_SOURCE),
        help="Sumber gambar (0 / webcam:0, URL ESP32-CAM MJPEG/snapshot, atau http-push)",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Ambil foto otomatis tiap 1.5 detik saat wajah terdeteksi",
    )
    args = parser.parse_args()

    if not is_valid_username(args.user):
        print(
            f"[ERROR] Username '{args.user}' tidak valid. Gunakan huruf kecil ASCII "
            "tanpa spasi (mis. 'andi', 'budi') dan bukan 'unknown'/'none'.",
            file=sys.stderr,
        )
        return 1

    if not config.YUNET_MODEL_PATH.is_file():
        print(
            f"[ERROR] Model YuNet tidak ditemukan di {config.YUNET_MODEL_PATH}. "
            "Jalankan `python download_models.py` terlebih dahulu.",
            file=sys.stderr,
        )
        return 1

    user_dir: Path = config.DATASET_DIR / args.user
    user_dir.mkdir(parents=True, exist_ok=True)

    detector = cv2.FaceDetectorYN.create(
        model=str(config.YUNET_MODEL_PATH),
        config="",
        input_size=(320, 320),
        score_threshold=config.YUNET_SCORE_THRESHOLD,
        nms_threshold=config.YUNET_NMS_THRESHOLD,
        top_k=config.YUNET_TOP_K,
    )

    image_source = create_image_source(
        args.source,
        width=config.CAMERA_WIDTH,
        height=config.CAMERA_HEIGHT,
        timeout_sec=config.SOURCE_TIMEOUT_SEC,
        poll_interval_ms=config.SNAPSHOT_POLL_INTERVAL_MS,
    )
    if not image_source.open():
        print(f"[ERROR] Gagal membuka sumber gambar: {args.source}", file=sys.stderr)
        return 1

    existing = len(list(user_dir.glob("*.jpg")))
    captured = 0
    last_capture_time = 0.0
    input_size = (320, 320)

    print(f"Enroll user '{args.user}' dari {image_source.label} -> target {args.count} foto di {user_dir}")
    print("Tekan [SPACE] untuk simpan foto (atau mode --auto), [Q] untuk batal.")

    try:
        while captured < args.count:
            frame = image_source.read()
            if frame is None:
                if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                    break
                continue

            h, w = frame.shape[:2]
            if (w, h) != input_size:
                detector.setInputSize((w, h))
                input_size = (w, h)

            _, faces = detector.detect(frame)
            face = select_largest_face(faces)

            display = frame.copy()
            if face is not None:
                x, y, bw, bh = (int(face[0]), int(face[1]), int(face[2]), int(face[3]))
                cv2.rectangle(display, (x, y), (x + bw, y + bh), (0, 220, 0), 2)
                prompt = "Wajah OK - Tekan SPACE" if not args.auto else "Wajah OK - Auto capture..."
                color = (0, 220, 0)
            else:
                prompt = "Arahkan wajah ke kamera (30-60 cm)"
                color = (0, 0, 230)

            cv2.putText(
                display,
                f"Enroll: {args.user} ({captured}/{args.count}) | {prompt}",
                (10, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                2,
            )
            cv2.imshow("Vision Node - Enroll Dataset", display)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break

            now = time.monotonic()
            should_save = False
            if face is not None:
                if args.auto and (now - last_capture_time) >= 1.5:
                    should_save = True
                elif key == ord(" "):
                    should_save = True

            if should_save:
                idx = existing + captured + 1
                out_path = user_dir / f"{args.user}_{idx:02d}.jpg"
                cv2.imwrite(str(out_path), frame)
                captured += 1
                last_capture_time = now
                print(f"[SAVED] {out_path} ({captured}/{args.count})")
    finally:
        image_source.close()
        cv2.destroyAllWindows()

    print(f"Selesai: {captured} foto tersimpan untuk user '{args.user}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
