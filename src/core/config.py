"""
Konfigurasi Bot Scribd Downloader
=================================
Nilai yang bisa diubah dibaca dari file .env (lihat .env di root project).
File ini HANYA jembatan: membaca .env → jadi variabel Python, lalu merakit
struktur (dict harga/limit, URL webhook, path folder) yang dipakai modul lain.

- Rahasia & setelan (token, admin, KlikQRIS, webhook, worker, harga/durasi/limit
  membership, timezone, invoice) → dari .env, dengan default aman di sini.
- Cookie Scribd → dari database (bot_state), di-set via admin panel (persisten).
- Struktur tetap (MembershipTier, TIER_NAMES/EMOJI, path DOWNLOAD_DIR/DB_FILE)
  → didefinisikan di sini karena bagian dari kode, bukan setelan.
"""

import os
from dotenv import load_dotenv

from src.paths import DATA_DIR, ASSETS_DIR, DOWNLOAD_DIR, ENV_FILE

# Muat variabel dari file .env di ROOT project (kalau ada). Path eksplisit agar
# .env tetap kebaca apa pun cwd tempat bot dijalankan.
load_dotenv(ENV_FILE)


def _env(key: str, default: str = "") -> str:
    """Ambil string dari .env; fallback ke default kalau tak ada/kosong."""
    v = os.getenv(key)
    return v if v not in (None, "") else default


def _env_int(key: str, default: int) -> int:
    """Ambil int dari .env; fallback ke default kalau tak ada/invalid."""
    v = os.getenv(key)
    if v in (None, ""):
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ================= BOT CONFIGURATION =================

# Token Bot Telegram (dari @BotFather) — WAJIB diisi di .env
TOKEN_BOT = _env("TOKEN_BOT", "")

# Telegram User ID Admin — WAJIB diisi di .env
ADMIN_ID = _env_int("ADMIN_ID", 0)

# ================= SCRIBD COOKIE =================

# Cookie Scribd TIDAK lagi hardcode di sini — sumbernya adalah database
# (tabel bot_state: 'cookie_session' / 'cookie_ubtc'), di-set via admin panel
# dan persisten. Simbol ini disisakan (banyak file meng-import) sebagai
# fallback kosong; nilai sesungguhnya diambil dari DB saat runtime.
SCRIBD_SESSION_COOKIE = ""
SCRIBD_UBTC_COOKIE = ""

# ================= DIRECTORY =================

# Folder untuk download — DOWNLOAD_DIR di-import dari src.paths (anchor ke root).

# Database file (SQLite) — di dalam folder data/
DB_FILE = os.path.join(DATA_DIR, "bot_data.db")

# Catatan: path file JSON lama (bot_data.json, dll) TIDAK didefinisikan di sini —
# proses migrasi di database.py membukanya dari folder data/.

# Banner image untuk /start dashboard (auto-detect di folder assets/: banner.png/jpg/...)
BANNER_FILE = None
for ext in ['png', 'jpg', 'jpeg', 'webp', 'gif']:
    _path = os.path.join(ASSETS_DIR, f"banner.{ext}")
    if os.path.exists(_path):
        BANNER_FILE = _path
        break

# ================= MEMBERSHIP CONFIGURATION =================

# Tier membership
class MembershipTier:
    FREE = "free"
    DAILY = "daily"
    MONTHLY = "monthly"

# Limit download per tier (per hari) — nilai dari .env, ubah bebas
DOWNLOAD_LIMITS = {
    MembershipTier.FREE: _env_int("LIMIT_FREE", 1),
    MembershipTier.DAILY: _env_int("LIMIT_DAILY", 4),
    MembershipTier.MONTHLY: _env_int("LIMIT_MONTHLY", 15),
}

# Harga membership (Rupiah) — nilai dari .env, ubah bebas
MEMBERSHIP_PRICES = {
    MembershipTier.DAILY: _env_int("PRICE_DAILY", 2000),
    MembershipTier.MONTHLY: _env_int("PRICE_MONTHLY", 5000),
}

# Durasi membership (hari) — nilai dari .env, ubah bebas
MEMBERSHIP_DURATION = {
    MembershipTier.DAILY: _env_int("DURATION_DAILY", 1),
    MembershipTier.MONTHLY: _env_int("DURATION_MONTHLY", 30),
}

# Nama tier untuk display
TIER_NAMES = {
    MembershipTier.FREE: "Free",
    MembershipTier.DAILY: "Daily",
    MembershipTier.MONTHLY: "Monthly",
}

# Emoji untuk tier
TIER_EMOJI = {
    MembershipTier.FREE: "⭐",
    MembershipTier.DAILY: "⚡",
    MembershipTier.MONTHLY: "👑",
}

# ================= WORKER =================

# Jumlah Selenium worker (sesuaikan CPU/RAM server) — dari .env
WORKER_COUNT = _env_int("WORKER_COUNT", 4)

# ================= PAYMENT GATEWAY (KLIKQRIS) =================

# Kredensial KlikQRIS — WAJIB diisi di .env
KLIKQRIS_API_KEY = _env("KLIKQRIS_API_KEY", "")
KLIKQRIS_MERCHANT_ID = _env("KLIKQRIS_MERCHANT_ID", "")

# Webhook Configuration — host/port dari .env; path & URL dirakit di sini
# Format: http://<IP_SERVER>:<PORT>/webhook/klikqris
WEBHOOK_HOST = _env("WEBHOOK_HOST", "127.0.0.1")
WEBHOOK_PORT = _env_int("WEBHOOK_PORT", 8080)
WEBHOOK_PATH = "/webhook/klikqris"
WEBHOOK_URL = f"http://{WEBHOOK_HOST}:{WEBHOOK_PORT}{WEBHOOK_PATH}"

# ================= TIMEZONE =================

# Timezone untuk reset harian (WIB = UTC+7)
TIMEZONE_OFFSET = _env_int("TIMEZONE_OFFSET", 7)

# ================= INVOICE SETTINGS =================

# Waktu expired invoice (dalam menit)
INVOICE_EXPIRY_MINUTES = _env_int("INVOICE_EXPIRY_MINUTES", 15)

# Prefix untuk reference invoice
INVOICE_PREFIX = _env("INVOICE_PREFIX", "SCRIBD")