"""
Daily Stats Reset & Health Check
=================================
- Reset statistik harian tiap jam 00:00 WIB
- Health check endpoint via Flask
- Alert scheduler
"""

import asyncio
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def _seconds_until_wib_midnight(now_wib: datetime) -> float:
    """Detik dari now_wib sampai 00:00 WIB berikutnya.

    now_wib harus datetime WIB (lihat Database._now_wib). Dipisah agar bisa diuji
    tanpa menyentuh jam sistem: pastikan target jatuh di tengah malam WIB
    (17:00 UTC), bukan tengah malam waktu server (yang di produksi = UTC).
    """
    tomorrow = now_wib + timedelta(days=1)
    reset_time = tomorrow.replace(hour=0, minute=0, second=0, microsecond=0)
    return (reset_time - now_wib).total_seconds()


async def daily_stats_reset():
    """Reset statistik harian tiap jam 00:00 WIB."""
    from src.core.database import Database
    while True:
        # Pakai waktu WIB (bukan jam server) supaya reset benar-benar jatuh di
        # 00:00 WIB meski server berjalan di UTC/zona lain.
        now = Database._now_wib()
        wait_seconds = _seconds_until_wib_midnight(now)

        logger.info(f"Daily stats reset in {wait_seconds/3600:.1f} hours")
        await asyncio.sleep(wait_seconds)

        # Reset daily stats
        try:
            from src.core.database import db
            db.set_bot_state("daily_success", "0")
            db.set_bot_state("daily_failed", "0")
            db.set_bot_state("daily_total", "0")
            logger.info("✅ Daily stats reset at 00:00 WIB")
        except Exception as e:
            logger.error(f"Daily stats reset failed: {e}")


async def health_check_scheduler():
    """Periodic health check tiap 5 menit."""
    while True:
        await asyncio.sleep(300)  # 5 menit

        try:
            from src.core.database import db
            from src.utils.health import health_monitor

            # Check queue length
            from src.core.models import download_queue
            await health_monitor.check_queue_length(download_queue.get_total())

            # Disk usage alert DIMATIKAN: di Windows path "/" me-resolve ke drive C
            # yang memang sering >85%, dan cek ini tanpa cooldown → spam tiap 5 menit.

        except Exception as e:
            logger.error(f"Health check scheduler error: {e}")
