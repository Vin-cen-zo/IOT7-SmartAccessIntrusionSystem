"""Logika konfirmasi frame berturut-turut dan anti-flood cooldown (docs/architecture.md)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence


@dataclass(frozen=True)
class RecognitionResult:
    """Hasil klasifikasi wajah untuk satu frame."""

    face_valid: bool
    user: str
    score: float
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    landmarks: Optional[tuple[tuple[int, int], ...]] = None

    @property
    def area(self) -> int:
        return max(0, self.bbox[2]) * max(0, self.bbox[3])


class ConfirmationTracker:
    """Memastikan label yang sama terdeteksi N frame berturut-turut dan memenuhi cooldown.

    Mendukung multi-wajah: melacak streak tiap label secara independen dalam satu frame,
    memprioritaskan wajah terdaftar (`face_valid=True`) di atas `unknown` agar orang lain
    di latar belakang tidak menggagalkan autentikasi user yang sah.
    """

    def __init__(self, confirm_frames: int = 5, cooldown_ms: int = 3000) -> None:
        if confirm_frames < 1:
            raise ValueError("confirm_frames must be >= 1")
        if cooldown_ms < 0:
            raise ValueError("cooldown_ms must be >= 0")

        self.confirm_frames = confirm_frames
        self.cooldown_ms = cooldown_ms

        self.label_counts: Dict[str, int] = {}
        self.current_label: Optional[str] = None
        self.consecutive_count: int = 0
        self.last_publish_ms: Optional[float] = None

    def reset(self) -> None:
        """Reset seluruh penghitung frame berturut-turut (dipanggil saat tidak ada wajah)."""
        self.label_counts.clear()
        self.current_label = None
        self.consecutive_count = 0

    def cooldown_remaining_ms(self, now_ms: Optional[float] = None) -> float:
        """Sisa waktu cooldown dalam milidetik (0 jika siap publish)."""
        if self.last_publish_ms is None:
            return 0.0
        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        remaining = self.cooldown_ms - (now - self.last_publish_ms)
        return max(0.0, remaining)

    def _sync_primary_status(self, frame_best: Dict[str, RecognitionResult]) -> None:
        """Perbarui `current_label` dan `consecutive_count` untuk indikator UI/status."""
        if not self.label_counts:
            self.current_label = None
            self.consecutive_count = 0
            return

        # Prioritaskan user terdaftar (face_valid=True), lalu streak tertinggi, lalu skor
        best_label = max(
            self.label_counts.keys(),
            key=lambda lbl: (
                1 if frame_best[lbl].face_valid else 0,
                self.label_counts[lbl],
                frame_best[lbl].score,
            ),
        )
        self.current_label = best_label
        self.consecutive_count = self.label_counts[best_label]

    def update_many(
        self,
        results: Sequence[RecognitionResult],
        now_ms: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Proses seluruh wajah yang terdeteksi dalam satu frame.

        - Jika `results` kosong (tidak ada wajah): reset semua counter dan jangan publish.
        - Tiap label unik yang hadir di frame ini menambah streak +1; label yang hilang di-reset.
        - Jika ada wajah valid di frame, kandidat valid diprioritaskan dan `unknown` tidak dipublish
          agar bystander tidak membatalkan jendela MFA user terdaftar.
        """
        if not results:
            self.reset()
            return None

        # Ambil skor terbaik untuk tiap label unik yang muncul pada frame ini
        frame_best: Dict[str, RecognitionResult] = {}
        for res in results:
            prev = frame_best.get(res.user)
            if prev is None or (res.score, res.area) > (prev.score, prev.area):
                frame_best[res.user] = res

        # Update streak hanya untuk label yang hadir di frame ini; lainnya otomatis ter-reset
        self.label_counts = {
            label: self.label_counts.get(label, 0) + 1 for label in frame_best
        }
        self._sync_primary_status(frame_best)

        has_any_valid_face = any(res.face_valid for res in frame_best.values())
        ready_candidates = [
            res
            for label, res in frame_best.items()
            if self.label_counts[label] >= self.confirm_frames
            and (res.face_valid or not has_any_valid_face)
        ]

        if not ready_candidates:
            return None

        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        if self.last_publish_ms is not None and (now - self.last_publish_ms) < self.cooldown_ms:
            return None

        chosen = max(
            ready_candidates,
            key=lambda r: (1 if r.face_valid else 0, r.score, r.area),
        )

        self.last_publish_ms = now
        self.label_counts[chosen.user] = 0
        self._sync_primary_status(frame_best)

        return {
            "face_valid": bool(chosen.face_valid),
            "user": str(chosen.user),
            "score": round(float(chosen.score), 4),
        }

    def update(
        self,
        result: Optional[RecognitionResult],
        now_ms: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Wrapper 1-wajah untuk kompatibilitas mundur."""
        if result is None:
            return self.update_many([], now_ms=now_ms)
        return self.update_many([result], now_ms=now_ms)
