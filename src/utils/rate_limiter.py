"""
Rate Limiter
============
Mencegah abuse:
- Max request per menit per user
- Max antrian aktif per user
- Cooldown setelah download
"""

import time
import logging
from typing import Dict, Tuple
from collections import defaultdict

logger = logging.getLogger(__name__)


class RateLimiter:
    """Rate limiter per user."""

    def __init__(self, max_per_minute: int = 5, max_queue: int = 3, cooldown_seconds: int = 10):
        self.max_per_minute = max_per_minute
        self.max_queue = max_queue
        self.cooldown_seconds = cooldown_seconds
        self._requests: Dict[int, list] = defaultdict(list)  # user_id -> [timestamps]
        self._last_download: Dict[int, float] = {}  # user_id -> timestamp

    def check(self, user_id: int, active_queue: int = 0) -> Tuple[bool, str]:
        """
        Cek apakah user boleh request.
        Returns: (allowed, reason)
        """
        now = time.time()

        # Bersihkan request lama (> 1 menit)
        self._requests[user_id] = [
            t for t in self._requests[user_id]
            if now - t < 60
        ]

        # Cek rate per menit
        if len(self._requests[user_id]) >= self.max_per_minute:
            return False, f"Terlalu banyak request. Maks {self.max_per_minute} per menit. Tunggu sebentar."

        # Cek cooldown
        if user_id in self._last_download:
            elapsed = now - self._last_download[user_id]
            if elapsed < self.cooldown_seconds:
                wait = int(self.cooldown_seconds - elapsed)
                return False, f"Tunggu {wait} detik sebelum request lagi."

        # Cek antrian aktif
        if active_queue >= self.max_queue:
            return False, f"Maks {self.max_queue} antrian aktif. Tunggu sampai selesai."

        # Catat request
        self._requests[user_id].append(now)
        return True, ""

    def record_download(self, user_id: int):
        """Catat waktu download selesai."""
        self._last_download[user_id] = time.time()

    def get_remaining_cooldown(self, user_id: int) -> int:
        """Ambil sisa cooldown dalam detik."""
        if user_id not in self._last_download:
            return 0
        elapsed = time.time() - self._last_download[user_id]
        return max(0, int(self.cooldown_seconds - elapsed))


# Global instance
rate_limiter = RateLimiter()
