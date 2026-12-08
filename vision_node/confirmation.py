"""Logika konfirmasi frame berturut-turut dan anti-flood cooldown (docs/architecture.md).

Mendukung multi-wajah dan multi-hasil keamanan per sumber gambar (`source_id`):
- Setiap label unik dilacak streak-nya secara independen.
- Cooldown 3000 ms diterapkan per label pada masing-masing sumber sehingga dua user
  terdaftar yang terdeteksi bersamaan tetap dapat memicu hasil autentikasi masing-masing.
- Wajah terdaftar (`face_valid=True`) selalu diprioritaskan di atas `unknown` agar
  bystander tidak menggagalkan jendela MFA user yang sah.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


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
    """Pelacak konfirmasi N-frame & cooldown per label untuk satu sumber gambar."""

    def __init__(
        self,
        confirm_frames: int = 5,
        cooldown_ms: int = 3000,
        source_id: Optional[str] = None,
    ) -> None:
        if confirm_frames < 1:
            raise ValueError("confirm_frames must be >= 1")
        if cooldown_ms < 0:
            raise ValueError("cooldown_ms must be >= 0")

        self.confirm_frames = confirm_frames
        self.cooldown_ms = cooldown_ms
        self.source_id = source_id

        self.label_counts: Dict[str, int] = {}
        self.last_publish_ms_by_label: Dict[str, float] = {}
        self.current_label: Optional[str] = None
        self.consecutive_count: int = 0

    @property
    def last_publish_ms(self) -> Optional[float]:
        """Timestamp publish terakhir (lintas seluruh label pada sumber ini)."""
        if not self.last_publish_ms_by_label:
            return None
        return max(self.last_publish_ms_by_label.values())

    def reset(self) -> None:
        """Reset seluruh penghitung frame berturut-turut (dipanggil saat tidak ada wajah)."""
        self.label_counts.clear()
        self.current_label = None
        self.consecutive_count = 0

    def cooldown_remaining_ms(
        self,
        label: Optional[str] = None,
        now_ms: Optional[float] = None,
    ) -> float:
        """Sisa waktu cooldown (ms) untuk label tertentu atau label utama saat ini."""
        target = label if label is not None else self.current_label
        if target is not None:
            last_ms = self.last_publish_ms_by_label.get(target)
        else:
            last_ms = self.last_publish_ms

        if last_ms is None:
            return 0.0
        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        return max(0.0, self.cooldown_ms - (now - last_ms))

    def _sync_primary_status(self, frame_best: Dict[str, RecognitionResult]) -> None:
        """Perbarui `current_label` dan `consecutive_count` untuk indikator UI/status."""
        if not self.label_counts:
            self.current_label = None
            self.consecutive_count = 0
            return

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

    def update(
        self,
        results: Sequence[RecognitionResult],
        now_ms: Optional[float] = None,
    ) -> List[dict[str, Any]]:
        """Proses seluruh wajah yang terdeteksi dalam satu frame.

        Mengembalikan daftar payload siap-publish (0, 1, atau lebih):
        - Jika `results` kosong (tidak ada wajah): reset semua counter dan kembalikan `[]`.
        - Tiap label unik yang hadir di frame ini menambah streak +1; label yang hilang di-reset.
        - Jika ada wajah valid di frame, `unknown` ditekan agar bystander tidak membatalkan
          jendela MFA user terdaftar.
        - Setiap kandidat yang mencapai `confirm_frames` dan melewati cooldown per-label
          menghasilkan 1 payload JSON mandiri (diurutkan valid & skor tertinggi dulu).
        """
        if not results:
            self.reset()
            return []

        frame_best: Dict[str, RecognitionResult] = {}
        for res in results:
            prev = frame_best.get(res.user)
            if prev is None or (res.score, res.area) > (prev.score, prev.area):
                frame_best[res.user] = res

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
            return []

        ready_candidates.sort(
            key=lambda r: (1 if r.face_valid else 0, r.score, r.area),
            reverse=True,
        )

        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        payloads: List[dict[str, Any]] = []

        for candidate in ready_candidates:
            last_ms = self.last_publish_ms_by_label.get(candidate.user)
            if last_ms is not None and (now - last_ms) < self.cooldown_ms:
                continue

            self.last_publish_ms_by_label[candidate.user] = now
            self.label_counts[candidate.user] = 0

            payload: dict[str, Any] = {
                "face_valid": bool(candidate.face_valid),
                "user": str(candidate.user),
                "score": round(float(candidate.score), 4),
            }
            if self.source_id:
                payload["source"] = self.source_id
            payloads.append(payload)

        if payloads:
            self._sync_primary_status(frame_best)

        return payloads
