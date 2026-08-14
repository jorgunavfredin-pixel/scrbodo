"""
Cookie Rotation Manager
=======================
Mengelola pool cookie Scribd dengan auto-rotation kalau satu expired.
Fitur:
- Pool 2-3 cookie (utama + cadangan)
- Auto-detect cookie expired
- Rotate ke cookie berikutnya
- Tracking cookie usage
"""

import time
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict, List

logger = logging.getLogger(__name__)


class CookieRotator:
    """Manager untuk rotasi cookie Scribd."""

    def __init__(self):
        self._cookies: List[Dict] = []  # [{name, value, added_at, last_used, is_valid}]
        self._current_idx = 0
        self._last_check = 0
        self._check_interval = 600  # 10 menit

    def add_cookie(self, name: str, value: str):
        """Tambah cookie ke pool."""
        # Cek apakah sudah ada
        for c in self._cookies:
            if c["name"] == name and c["value"] == value:
                return

        self._cookies.append({
            "name": name,
            "value": value,
            "added_at": datetime.now().isoformat(),
            "last_used": None,
            "is_valid": True,
            "fail_count": 0,
        })
        logger.info(f"Cookie '{name}' ditambahkan ke pool (total: {len(self._cookies)})")

    def remove_cookie(self, name: str):
        """Hapus cookie dari pool."""
        self._cookies = [c for c in self._cookies if c["name"] != name]
        if self._current_idx >= len(self._cookies):
            self._current_idx = 0

    def get_current(self) -> Optional[Dict]:
        """Ambil cookie yang sedang aktif."""
        if not self._cookies:
            return None
        return self._cookies[self._current_idx]

    def get_current_value(self) -> str:
        """Ambil nilai cookie yang sedang aktif."""
        c = self.get_current()
        return c["value"] if c else ""

    def get_all_names(self) -> List[str]:
        """Ambil semua nama cookie."""
        return [c["name"] for c in self._cookies]

    def mark_invalid(self, name: str = None):
        """Tandai cookie sebagai invalid (expired)."""
        if name is None:
            # Tandai cookie saat ini
            if self._cookies:
                self._cookies[self._current_idx]["is_valid"] = False
                self._cookies[self._current_idx]["fail_count"] += 1
                logger.warning(f"Cookie '{self._cookies[self._current_idx]['name']}' ditandai invalid")
        else:
            for c in self._cookies:
                if c["name"] == name:
                    c["is_valid"] = False
                    c["fail_count"] += 1

    def mark_valid(self, name: str = None):
        """Tandai cookie sebagai valid."""
        target = name or (self._cookies[self._current_idx]["name"] if self._cookies else None)
        if target:
            for c in self._cookies:
                if c["name"] == target:
                    c["is_valid"] = True
                    c["fail_count"] = 0

    def rotate(self) -> bool:
        """Putar ke cookie valid berikutnya."""
        if not self._cookies:
            return False

        # Cari cookie valid selain yang sekarang
        for i in range(len(self._cookies)):
            idx = (self._current_idx + i + 1) % len(self._cookies)
            if self._cookies[idx]["is_valid"]:
                old_name = self._cookies[self._current_idx]["name"]
                self._current_idx = idx
                self._cookies[idx]["last_used"] = datetime.now().isoformat()
                logger.info(f"Cookie rotation: '{old_name}' → '{self._cookies[idx]['name']}'")
                return True

        # Tidak ada cookie valid
        logger.error("Semua cookie di pool tidak valid!")
        return False

    def report_failure(self) -> bool:
        """
        Laporkan kegagalan download.
        Otomatis mark invalid + rotate jika perlu.
        Returns: True jika ada cookie baru, False jika semua habis.
        """
        if not self._cookies:
            return False

        current = self._cookies[self._current_idx]
        current["fail_count"] += 1

        # Kalau sudah 3× gagal, tandai invalid
        if current["fail_count"] >= 3:
            current["is_valid"] = False
            logger.warning(f"Cookie '{current['name']}' gagal {current['fail_count']}× → invalid")

            # Coba rotate
            return self.rotate()

        return True

    def report_success(self):
        """Laporan download sukses — reset fail count."""
        if self._cookies:
            self._cookies[self._current_idx]["fail_count"] = 0
            self._cookies[self._current_idx]["is_valid"] = True
            self._cookies[self._current_idx]["last_used"] = datetime.now().isoformat()

    def get_status(self) -> Dict:
        """Ambil status semua cookie untuk display."""
        return {
            "current": self._current_idx,
            "total": len(self._cookies),
            "cookies": [
                {
                    "name": c["name"],
                    "valid": c["is_valid"],
                    "fail_count": c["fail_count"],
                    "last_used": c["last_used"],
                    "active": i == self._current_idx,
                }
                for i, c in enumerate(self._cookies)
            ],
        }


# Global instance
cookie_rotator = CookieRotator()
