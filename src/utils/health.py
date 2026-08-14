"""
Health Check & Monitoring
=========================
- Health endpoint untuk cek status bot
- Alert ke Telegram saat ada masalah
- Stats caching
"""

import time
import logging
import asyncio
from typing import Dict, Optional
from datetime import datetime

from src.core.database import db

logger = logging.getLogger(__name__)


class HealthMonitor:
    """Monitor kirim alert ke admin saat ada masalah."""

    def __init__(self, admin_id: int, bot_instance=None):
        self.admin_id = admin_id
        self.bot = bot_instance
        self.last_cookie_alert = None
        self.last_queue_alert = None
        self.alert_cooldown = 300  # 5 menit

    def set_bot(self, bot):
        """Set bot instance."""
        self.bot = bot

    async def check_cookie_expired(self, is_expired: bool):
        """Cek dan alert kalau cookie expired."""
        if not is_expired:
            return

        now = time.time()
        if self.last_cookie_alert and now - self.last_cookie_alert < self.alert_cooldown:
            return

        self.last_cookie_alert = now
        await self._send_alert(
            "🚨 <b>Cookie Expired!</b>\n\n"
            "Bot mendeteksi cookie Scribd sudah tidak valid.\n"
            "Semua download akan gagal sampai cookie diperbarui.\n\n"
            "🔧 Cara perbarui:\n"
            "1. Login ke Scribd di browser\n"
            "2. Ambil cookie <code>_scribd_session</code>\n"
            "3. Buka /panel → Set Cookie"
        )

    async def check_queue_length(self, queue_length: int):
        """Alert kalau antrian terlalu panjang."""
        if queue_length < 20:
            return

        now = time.time()
        if self.last_queue_alert and now - self.last_queue_alert < self.alert_cooldown:
            return

        self.last_queue_alert = now
        await self._send_alert(
            f"⚠️ <b>Antrian Panjang!</b>\n\n"
            f"Antrian download saat ini: {queue_length} request\n"
            f"Worker mungkin perlu ditambah."
        )

    async def check_disk_usage(self, path: str = "/"):
        """Alert kalau disk hampir penuh."""
        try:
            import shutil
            usage = shutil.disk_usage(path)
            percent = (usage.used / usage.total) * 100
            if percent > 85:
                await self._send_alert(
                    f"💾 <b>Disk Hampir Penuh!</b>\n\n"
                    f"Usage: {percent:.1f}%\n"
                    f"Free: {usage.free / (1024**3):.1f} GB\n"
                    f"Segera bersihkan file lama."
                )
        except Exception:
            pass

    async def _send_alert(self, message: str):
        """Kirim alert ke admin."""
        if not self.bot:
            return
        try:
            await self.bot.send_message(
                chat_id=self.admin_id,
                text=message,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error(f"Gagal kirim alert: {e}")


class StatsCache:
    """Cache statistik dashboard supaya tidak hit DB terus."""

    def __init__(self, ttl: int = 60):
        self.ttl = ttl
        self._cache: Dict[str, tuple] = {}  # key -> (data, timestamp)

    def get(self, key: str) -> Optional[dict]:
        """Ambil dari cache jika masih fresh."""
        if key in self._cache:
            data, ts = self._cache[key]
            if time.time() - ts < self.ttl:
                return data
            del self._cache[key]
        return None

    def set(self, key: str, data: dict):
        """Simpan ke cache."""
        self._cache[key] = (data, time.time())

    def invalidate(self, key: str = None):
        """Invalidasi cache."""
        if key:
            self._cache.pop(key, None)
        else:
            self._cache.clear()


# Global instances
stats_cache = StatsCache(ttl=60)

# Global health monitor — admin_id di-set dari config; bot instance di-set saat
# post_init (main.py memanggil health_monitor.set_bot). Dibuat di sini agar bisa
# di-import langsung oleh handlers.py & scheduler.py.
from src.core.config import ADMIN_ID
health_monitor = HealthMonitor(ADMIN_ID)
