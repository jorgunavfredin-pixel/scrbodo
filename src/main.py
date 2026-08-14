"""
Bot Telegram Scribd Downloader - Complete Version with Membership
==================================================================
Fitur:
- Sistem antrian dengan edit message
- Deteksi cookie expired
- Notifikasi otomatis ke admin
- Admin panel dengan inline keyboard
- Statistik download
- Error handling yang informatif
- Membership system (Free, Daily, Monthly)
- Payment gateway integration (Pakasir)
- Auto-cleanup expired/cancelled payments

CARA MENGGUNAKAN:
1. Isi konfigurasi di file .env (root project)
2. Jalankan dari root: python run.py

STRUKTUR FILE (package src/):
- run.py                     → Entry point (root)
- src/paths.py               → Anchor path data/assets/logs
- src/main.py                → Orkestrasi (file ini) + main()
- src/core/config.py         → Loader .env → konfigurasi bot
- src/core/models.py         → Data classes & helpers
- src/core/database.py       → SQLite layer + migrasi JSON
- src/core/handlers.py       → User & payment handlers
- src/payments/payment.py    → Payment gateway (KlikQRIS)
- src/shop/shop.py           → Katalog & order toko
- src/admin/admin.py         → Admin panel & commands
- src/workers/               → workers, downloader, cookie_rotator (Selenium)
- src/utils/                 → health, scheduler, renewal, lang, formatters, rate_limiter
"""

import os
import logging
import asyncio
from logging.handlers import RotatingFileHandler

from src.paths import LOGS_DIR

# Setup logging — SATU kali saja (fix duplikat sebelumnya).
# RotatingFileHandler: bot.log dibatasi 5 MB, simpan 3 backup (bot.log.1..3).
# Total maksimal ~20 MB — file aktif selalu ringan dipantau (Get-Content -Wait),
# tidak lagi membengkak tanpa batas seperti FileHandler biasa.
os.makedirs(LOGS_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOGS_DIR, "bot.log")
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        RotatingFileHandler(
            LOG_FILE,
            maxBytes=5 * 1024 * 1024,   # 5 MB per file
            backupCount=3,              # simpan 3 file lama
            encoding='utf-8',
        ),
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger(__name__)

# Suppress noisy loggers
for noisy in ['httpx', 'httpcore', 'asyncio', 'selenium', 'urllib3',
              'webdriver_manager', 'telegram.ext', 'aiohttp', 'werkzeug']:
    logging.getLogger(noisy).setLevel(logging.WARNING)

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters
)

from src.core.config import TOKEN_BOT, ADMIN_ID, DOWNLOAD_DIR, DB_FILE, WEBHOOK_URL, WORKER_COUNT
from src.core.models import bot_data
from src.core.database import db
from src.payments.payment import payment_manager, start_webhook_server, set_main_loop
from src.utils.health import HealthMonitor, stats_cache, health_monitor
from src.workers.cookie_rotator import cookie_rotator
from src.utils.scheduler import daily_stats_reset, health_check_scheduler
from src.utils.renewal_scheduler import send_renewal_reminders

from src.core.handlers import (
    start,
    handle_message,
    callback_handler,
    worker_loop,
    payment_auto_watcher,
    subscription_watcher,
    on_payment_completed,
    bot_instance,
)
import src.core.handlers as handlers

from src.admin.admin import (
    admin_panel,
    admin_callback_handler,
    admin_message_handler,
)

# ================= HEALTH MONITOR ====================
# health_monitor adalah instance global dari health.py (dipakai bersama
# handlers.py & scheduler.py). Di sini cukup pastikan admin_id sesuai config.
health_monitor.admin_id = ADMIN_ID

# Buat folder download jika belum ada
if not os.path.exists(DOWNLOAD_DIR):
    os.makedirs(DOWNLOAD_DIR)

# ================= WORKER POOL ====================
from src.workers.workers import SeleniumWorker

# WORKER_COUNT diambil dari config (.env). Sesuaikan CPU/RAM server.
workers = []
worker_queue = asyncio.Queue()

async def init_workers():
    """Inisialisasi worker pool."""
    global workers
    for i in range(WORKER_COUNT):
        try:
            w = SeleniumWorker(i)
            if w.is_alive():
                workers.append(w)
                logger.info(f"Worker {i}: ready")
            else:
                logger.warning(f"Worker {i}: failed to start")
        except Exception as e:
            logger.error(f"Worker {i}: error - {e}")
    
    if not workers:
        logger.critical("TIDAK ADA WORKER YANG JALAN! Download tidak akan berfungsi.")
    else:
        logger.info(f"✅ {len(workers)} worker ready")

def cleanup_workers():
    """Tutup semua worker saat shutdown."""
    for w in workers:
        w.quit()
    logger.info("All workers closed")


def _init_cookies():
    """Inisialisasi pool cookie dari database (bot_state)."""
    from src.core.models import bot_data

    # Cookie utama dari DB (di-set via admin panel, persisten)
    main_cookie = bot_data.cookie_session or db.get_bot_state("cookie_session")
    if main_cookie:
        cookie_rotator.add_cookie("main", main_cookie)

    # Cookie tambahan dari database (jika ada)
    backup_cookies_raw = db.get_bot_state("backup_cookies")
    if backup_cookies_raw:
        try:
            import json
            backups = json.loads(backup_cookies_raw)
            for i, c in enumerate(backups):
                name = c.get("name", f"backup_{i+1}")
                value = c.get("value", "")
                if value:
                    cookie_rotator.add_cookie(name, value)
        except Exception:
            pass

    logger.info(f"Cookie pool initialized: {len(cookie_rotator.get_all_names())} cookies")


# ================= MAIN =================

async def post_init(application):
    """Jalankan setelah bot start."""
    handlers.bot_instance = application.bot
    health_monitor.set_bot(application.bot)

    # Simpan reference event loop utama untuk dispatch webhook (thread-safe).
    # WAJIB sebelum start_webhook_server agar webhook bisa memicu aktivasi async.
    set_main_loop(asyncio.get_running_loop())

    # Init worker pool
    await init_workers()

    # Start webhook server (KlikQRIS) — jalur utama callback pembayaran
    start_webhook_server()
    logger.info("🌐 Webhook server started!")

    # Migrate data dari JSON ke SQLite (jika ada)
    # Otomatis dilakukan oleh Database.__init__

    # Auto-cleanup expired payments
    cleaned = db.cleanup_old_payments(max_age_days=7)
    if cleaned > 0:
        logger.info(f"🗑️ Cleaned up {cleaned} old payments on startup")

    # Start queue consumer — SATU loop per worker Selenium, jadi download jalan
    # PARALEL sebanyak WORKER_COUNT (tiap worker ambil item dari antrian sendiri).
    for w in workers:
        asyncio.create_task(worker_loop(w))
    logger.info(f"🔄 {len(workers)} queue consumer started (paralel = jumlah worker)!")

    # Start payment watcher
    asyncio.create_task(payment_auto_watcher())
    logger.info("💳 Payment watcher started!")

    # Start subscription watcher
    asyncio.create_task(subscription_watcher(check_interval_hours=6))
    logger.info("Subscription watcher started!")
    
    # Renewal reminders scheduler
    asyncio.create_task(send_renewal_reminders())
    logger.info("Renewal reminder scheduler started!")
    
    # Start daily stats reset scheduler (00:00 WIB)
    asyncio.create_task(daily_stats_reset())
    logger.info("⏰ Daily stats reset scheduler started!")

    # Start health check scheduler
    asyncio.create_task(health_check_scheduler())
    logger.info("💓 Health check scheduler started!")

    # Init cookie rotation (load default + backup cookies)
    _init_cookies()

    # Log info
    logger.info(f"Database: {DB_FILE}")
    logger.info(f"Workers: {len(workers)}/{WORKER_COUNT}")
    logger.info(f"Webhook: {WEBHOOK_URL}")

def main():
    """Entry point utama — dipanggil dari run.py di root project."""
    # Cleanup download directory
    if os.path.exists(DOWNLOAD_DIR):
        import shutil
        for item in os.listdir(DOWNLOAD_DIR):
            item_path = os.path.join(DOWNLOAD_DIR, item)
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)
            except Exception:
                pass

    app = ApplicationBuilder().token(TOKEN_BOT).post_init(post_init).build()
    
    # Error handler — skip blocked users & network errors
    async def error_handler(update, context):
        import telegram.error
        err_str = str(context.error).lower()
        if isinstance(context.error, telegram.error.Forbidden):
            return  # user blocked bot, skip silently
        elif isinstance(context.error, telegram.error.NetworkError):
            logger.warning(f"⚠️ Network error: {context.error}")
        else:
            logger.error(f"❌ Unhandled error: {context.error}")
    
    app.add_error_handler(error_handler)
    
    # User commands
    app.add_handler(CommandHandler('start', start))
    
    # Admin panel
    app.add_handler(CommandHandler('panel', admin_panel))
    
    # Admin message handler (for awaiting input) — BEFORE general message handler
    async def _admin_msg_wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        handled = await admin_message_handler(update, context)
        if not handled:
            await handle_message(update, context)
    
    # Photo handler (for broadcast with image)
    async def _admin_photo_wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        handled = await admin_message_handler(update, context)
        # Photos from non-admin are ignored
    
    # Callback query handler
    app.add_handler(CallbackQueryHandler(callback_handler))
    
    # Message handler (admin + user combined)
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), _admin_msg_wrapper))
    
    # Photo handler (admin broadcast with image)
    app.add_handler(MessageHandler(filters.PHOTO, _admin_photo_wrapper))
    
    logger.info("Bot Scribd Downloader (with Membership) Berjalan...")
    logger.info(f"Download directory: {DOWNLOAD_DIR}")
    logger.info(f"Admin ID: {ADMIN_ID}")
    logger.info(f"Webhook URL: {WEBHOOK_URL}")
    logger.info(f"Admin panel: /panel")
    
    try:
        app.run_polling()
    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C / sinyal stop — shutdown rapi tanpa traceback jelek
        logger.info("🛑 Sinyal shutdown diterima, menutup bot dengan rapi...")
    finally:
        _graceful_shutdown()


def _graceful_shutdown():
    """Tutup semua resource dengan rapi saat bot berhenti.

    Dipanggil sekali di finally main(). Urutan: tutup worker Selenium (lepas
    browser/driver), lalu tutup koneksi DB (checkpoint WAL). Setiap langkah
    dibungkus try/except supaya satu kegagalan tidak menghalangi langkah lain
    dan proses tetap keluar bersih.
    """
    try:
        cleanup_workers()
    except Exception as e:
        logger.error(f"Error saat menutup workers: {e}")

    try:
        db.close_all()
        logger.info("🗄️ Koneksi database ditutup (WAL checkpoint).")
    except Exception as e:
        logger.error(f"Error saat menutup database: {e}")

    logger.info("✅ Shutdown selesai.")