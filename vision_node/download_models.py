"""Unduh model ONNX resmi OpenCV Zoo (YuNet & SFace) ke `vision_node/models/`."""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

import config

MODELS = {
    config.YUNET_MODEL_PATH: (
        "https://github.com/opencv/opencv_zoo/raw/main/models/"
        "face_detection_yunet/face_detection_yunet_2023mar.onnx"
    ),
    config.SFACE_MODEL_PATH: (
        "https://github.com/opencv/opencv_zoo/raw/main/models/"
        "face_recognition_sface/face_recognition_sface_2021dec.onnx"
    ),
}


def download_file(url: str, dest: Path, force: bool = False) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0 and not force:
        print(f"[SKIP] Sudah ada: {dest.name} ({dest.stat().st_size / 1024:.1f} KB)")
        return

    tmp_path = dest.with_suffix(dest.suffix + ".part")
    print(f"[GET]  Mengunduh {dest.name} dari OpenCV Zoo...")
    try:
        urllib.request.urlretrieve(url, tmp_path)
        tmp_path.replace(dest)
        size_mb = dest.stat().st_size / (1024 * 1024)
        print(f"[OK]   Tersimpan: {dest} ({size_mb:.2f} MB)")
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink()
        raise RuntimeError(f"Gagal mengunduh {url}: {exc}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Unduh model ONNX YuNet & SFace dari OpenCV Zoo."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Unduh ulang meskipun file model sudah ada.",
    )
    args = parser.parse_args()

    try:
        for dest, url in MODELS.items():
            download_file(url, dest, force=args.force)
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    print("Semua model siap digunakan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
