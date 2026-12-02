"""Logika konfirmasi frame berturut-turut dan anti-flood cooldown (docs/architecture.md)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class RecognitionResult:
    """Hasil klasifikasi wajah untuk satu frame."""

    face_valid: bool
    user: str
    score: float
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    landmarks: Optional[tuple[tuple[int, int], ...]] = None


class ConfirmationTracker:
    """Memastikan label yang sama terdeteksi N frame berturut-turut dan memenuhi cooldown."""

    def __init__(self, confirm_frames: int = 5, cooldown_ms: int = 3000) -> None:
        if confirm_frames < 1:
            raise ValueError("confirm_frames must be >= 1")
        if cooldown_ms < 0:
            raise ValueError("cooldown_ms must be >= 0")

        self.confirm_frames = confirm_frames
        self.cooldown_ms = cooldown_ms

        self.current_label: Optional[str] = None
        self.consecutive_count: int = 0
        self.last_publish_ms: Optional[float] = None

    def reset(self) -> None:
        """Reset penghitung frame berturut-turut (dipanggil saat tidak ada wajah)."""
        self.current_label = None
        self.consecutive_count = 0

    def cooldown_remaining_ms(self, now_ms: Optional[float] = None) -> float:
        """Sisa waktu cooldown dalam milidetik (0 jika siap publish)."""
        if self.last_publish_ms is None:
            return 0.0
        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        remaining = self.cooldown_ms - (now - self.last_publish_ms)
        return max(0.0, remaining)

    def update(
        self,
        result: Optional[RecognitionResult],
        now_ms: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Proses hasil satu frame.

        Mengembalikan payload dict siap-publish ke `security/vision/result`
        hanya jika label yang sama terdeteksi `confirm_frames` kali berturut-turut
        dan jarak dari publish terakhir >= `cooldown_ms`.
        Jika tidak ada wajah (`result is None`), reset counter dan jangan publish.
        """
        if result is None:
            self.reset()
            return None

        label = result.user
        if label == self.current_label:
            self.consecutive_count += 1
        else:
            self.current_label = label
            self.consecutive_count = 1

        if self.consecutive_count < self.confirm_frames:
            return None

        now = time.monotonic() * 1000.0 if now_ms is None else now_ms
        if self.last_publish_ms is not None and (now - self.last_publish_ms) < self.cooldown_ms:
            return None

        self.last_publish_ms = now
        self.consecutive_count = 0

        return {
            "face_valid": bool(result.face_valid),
            "user": str(result.user),
            "score": round(float(result.score), 4),
        }
