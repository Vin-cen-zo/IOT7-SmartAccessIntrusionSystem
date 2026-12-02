"""Pipeline Deteksi & Pengenalan Wajah berbasis OpenCV YuNet + SFace."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from confirmation import RecognitionResult

logger = logging.getLogger(__name__)

USERNAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def is_valid_username(name: str) -> bool:
    """Validasi format <username>: lowercase ASCII tanpa spasi (sesuai docs/architecture.md)."""
    return bool(USERNAME_PATTERN.match(name)) and name not in {"unknown", "none"}


def select_largest_face(faces: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """Pilih wajah terbesar (terdekat dengan kamera pintu) dari hasil deteksi YuNet."""
    if faces is None or len(faces) == 0:
        return None
    areas = faces[:, 2] * faces[:, 3]
    best_idx = int(np.argmax(areas))
    return faces[best_idx]


class FaceRecognizer:
    """Wrapper OpenCV YuNet (detektor) + SFace (embedding & cosine matching)."""

    def __init__(
        self,
        yunet_model_path: Path,
        sface_model_path: Path,
        dataset_dir: Path,
        cosine_threshold: float = 0.363,
        score_threshold: float = 0.85,
        nms_threshold: float = 0.3,
        top_k: int = 5000,
    ) -> None:
        self.yunet_model_path = Path(yunet_model_path)
        self.sface_model_path = Path(sface_model_path)
        self.dataset_dir = Path(dataset_dir)
        self.cosine_threshold = float(cosine_threshold)

        self._ensure_models_exist()

        self._input_size: Tuple[int, int] = (320, 320)
        self.detector = cv2.FaceDetectorYN.create(
            model=str(self.yunet_model_path),
            config="",
            input_size=self._input_size,
            score_threshold=score_threshold,
            nms_threshold=nms_threshold,
            top_k=top_k,
        )
        self.recognizer = cv2.FaceRecognizerSF.create(
            model=str(self.sface_model_path),
            config="",
        )

        self.embeddings: Dict[str, List[np.ndarray]] = {}
        self.load_dataset()

    def _ensure_models_exist(self) -> None:
        missing = [
            p for p in (self.yunet_model_path, self.sface_model_path) if not p.is_file()
        ]
        if missing:
            missing_str = ", ".join(str(p) for p in missing)
            raise FileNotFoundError(
                f"Model ONNX tidak ditemukan: {missing_str}. "
                "Jalankan `python download_models.py` untuk mengunduh model YuNet & SFace."
            )

    def _set_input_size(self, width: int, height: int) -> None:
        if (width, height) != self._input_size:
            self.detector.setInputSize((width, height))
            self._input_size = (width, height)

    def detect_faces(self, image: np.ndarray) -> Optional[np.ndarray]:
        """Deteksi seluruh wajah pada citra BGR."""
        if image is None or image.size == 0:
            return None
        height, width = image.shape[:2]
        self._set_input_size(width, height)
        _, faces = self.detector.detect(image)
        return faces

    def extract_feature(self, image: np.ndarray, face: np.ndarray) -> np.ndarray:
        """Align, crop, dan ekstrak vektor embedding SFace dari 1 wajah."""
        aligned = self.recognizer.alignCrop(image, face)
        return self.recognizer.feature(aligned)

    def load_dataset(self) -> Dict[str, int]:
        """Muat dan hitung embedding semua foto di `dataset/<username>/*.jpg`.

        Mengembalikan mapping `{username: jumlah_embedding_valid}`.
        """
        self.embeddings.clear()
        summary: Dict[str, int] = {}

        if not self.dataset_dir.is_dir():
            logger.warning("Folder dataset tidak ditemukan: %s", self.dataset_dir)
            return summary

        for user_dir in sorted(self.dataset_dir.iterdir()):
            if not user_dir.is_dir():
                continue

            username = user_dir.name
            if not is_valid_username(username):
                logger.warning(
                    "Melewati folder '%s': nama user harus lowercase ASCII tanpa spasi "
                    "(dan bukan 'unknown'/'none').",
                    username,
                )
                continue

            user_features: List[np.ndarray] = []
            image_files = sorted(
                p
                for p in user_dir.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
            )

            for img_path in image_files:
                img = cv2.imread(str(img_path))
                if img is None:
                    logger.warning("Gagal membaca gambar dataset: %s", img_path)
                    continue

                faces = self.detect_faces(img)
                face = select_largest_face(faces)
                if face is None:
                    logger.warning("Tidak ada wajah terdeteksi pada: %s", img_path)
                    continue

                feature = self.extract_feature(img, face)
                user_features.append(feature)

            if user_features:
                self.embeddings[username] = user_features
                summary[username] = len(user_features)
                logger.info(
                    "Dataset dimuat: user='%s' (%d/%d foto valid)",
                    username,
                    len(user_features),
                    len(image_files),
                )
            else:
                logger.warning(
                    "User '%s' tidak memiliki foto wajah valid di %s",
                    username,
                    user_dir,
                )

        if not self.embeddings:
            logger.warning(
                "Dataset kosong! Semua wajah akan diklasifikasikan sebagai 'unknown'. "
                "Tambahkan 3-5 foto per user via `python enroll.py --user <nama>`."
            )

        return summary

    def match_feature(self, feature: np.ndarray) -> Tuple[bool, str, float]:
        """Bandingkan embedding dengan seluruh user, ambil skor cosine terbaik per user."""
        if not self.embeddings:
            return False, "unknown", 0.0

        best_user = "unknown"
        best_score = -1.0

        for username, ref_features in self.embeddings.items():
            user_best_score = max(
                float(
                    self.recognizer.match(
                        feature,
                        ref_feat,
                        cv2.FaceRecognizerSF_FR_COSINE,
                    )
                )
                for ref_feat in ref_features
            )
            if user_best_score > best_score:
                best_score = user_best_score
                best_user = username

        clamped_score = max(0.0, best_score)
        if best_score >= self.cosine_threshold:
            return True, best_user, clamped_score
        return False, "unknown", clamped_score

    def _build_result(self, frame: np.ndarray, face: np.ndarray) -> RecognitionResult:
        feature = self.extract_feature(frame, face)
        face_valid, user, score = self.match_feature(feature)

        x, y, w, h = (int(face[0]), int(face[1]), int(face[2]), int(face[3]))
        landmarks = tuple(
            (int(face[4 + i * 2]), int(face[5 + i * 2])) for i in range(5)
        )

        return RecognitionResult(
            face_valid=face_valid,
            user=user,
            score=score,
            bbox=(x, y, w, h),
            landmarks=landmarks,
        )

    def recognize_all_faces(self, frame: np.ndarray) -> List[RecognitionResult]:
        """Deteksi dan kenali seluruh wajah pada satu frame (diurutkan terbesar dulu)."""
        faces = self.detect_faces(frame)
        if faces is None or len(faces) == 0:
            return []

        areas = faces[:, 2] * faces[:, 3]
        sorted_indices = np.argsort(-areas)
        return [self._build_result(frame, faces[int(idx)]) for idx in sorted_indices]

    def recognize_frame(self, frame: np.ndarray) -> Optional[RecognitionResult]:
        """Deteksi dan kenali wajah utama (terbesar) pada satu frame kamera."""
        results = self.recognize_all_faces(frame)
        return results[0] if results else None
