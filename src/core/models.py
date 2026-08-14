"""
Models & Data Classes — Compatibility Layer
=============================================
File ini menyediakan backward compatibility untuk kode lama.
Semua operasi data sudah dipindah ke database.py (SQLite).
"""

import os
import re
import json
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Dict

from telegram import Message

from src.core.config import (
    MembershipTier,
    DOWNLOAD_LIMITS,
    MEMBERSHIP_DURATION,
    TIMEZONE_OFFSET,
)
from src.core.database import db

logger = logging.getLogger(__name__)

# ================= TIMEZONE HELPER =================

def get_wib_now() -> datetime:
    """Dapatkan waktu sekarang dalam WIB"""
    utc_now = datetime.now(timezone.utc)
    wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
    return utc_now.astimezone(wib)

def get_wib_date() -> str:
    """Dapatkan tanggal hari ini dalam WIB"""
    return get_wib_now().strftime("%Y-%m-%d")

def get_wib_datetime_str() -> str:
    """Dapatkan datetime string dalam WIB"""
    return get_wib_now().strftime("%Y-%m-%d %H:%M:%S")

# ================= DOWNLOAD ERROR =================

class DownloadError:
    SUCCESS = "success"
    COOKIE_EXPIRED = "cookie_expired"
    DOCUMENT_NOT_AVAILABLE = "document_not_available"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"

# ================= USER MEMBERSHIP (Compat) =================

@dataclass
class UserMembership:
    """Data membership user — compatibility wrapper."""
    user_id: int
    tier: str = MembershipTier.FREE
    expires_at: Optional[str] = None
    download_count: int = 0
    download_date: str = ""
    total_downloads: int = 0
    download_history: list = field(default_factory=list)
    referral_quota: int = 0
    referral_used: int = 0
    
    def is_expired(self) -> bool:
        """Cek apakah membership sudah expired"""
        if self.tier == MembershipTier.FREE:
            return False
        if not self.expires_at:
            return True
        expires = datetime.strptime(self.expires_at, "%Y-%m-%d %H:%M:%S")
        wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
        expires = expires.replace(tzinfo=wib)
        return get_wib_now() > expires
    
    def get_effective_tier(self) -> str:
        """Tier efektif: 'free' jika sudah expired, selain itu tier asli."""
        if self.is_expired():
            return MembershipTier.FREE
        return self.tier

    def get_remaining_downloads(self) -> int:
        """Delegate to database."""
        return db.get_remaining_downloads(self.user_id)
    
    def can_download(self) -> bool:
        return self.get_remaining_downloads() > 0
    
    def use_download(self) -> bool:
        # record_download kini return dict {consumed, bucket}; jaga kompatibilitas
        # boolean untuk pemanggil lama.
        return db.record_download(self.user_id).get("consumed", False)

    def add_to_history(self, file_name: str, url: str):
        db.add_to_history(self.user_id, file_name, url)

# ================= MEMBERSHIP MANAGER (Compat) =================

class MembershipManager:
    """Manager untuk membership data — compatibility wrapper."""
    
    def __init__(self):
        pass
    
    def load(self):
        # Data auto-loaded oleh Database
        pass
    
    def save(self):
        # Data auto-saved oleh Database
        pass
    
    def _row_to_membership(self, m: dict) -> UserMembership:
        """Konversi row dict dari DB → UserMembership. download_history bisa
        sudah berupa list (get_all_members) atau string JSON (get_membership)."""
        hist = m.get("download_history", [])
        if isinstance(hist, str):
            hist = json.loads(hist or "[]")
        return UserMembership(
            user_id=m["user_id"],
            tier=m["tier"],
            expires_at=m["expires_at"],
            download_count=m.get("download_count", 0),
            download_date=m.get("download_date", ""),
            total_downloads=m.get("total_downloads", 0),
            download_history=hist,
            referral_quota=m.get("referral_quota", 0) or 0,
            referral_used=m.get("referral_used", 0) or 0,
        )

    def get_member(self, user_id: int) -> UserMembership:
        m = db.get_membership(user_id)
        if not m:
            return UserMembership(user_id=user_id)
        return self._row_to_membership(m)

    @property
    def members(self) -> Dict[int, UserMembership]:
        """Semua membership sebagai {user_id: UserMembership} (compat admin.py)."""
        return {m["user_id"]: self._row_to_membership(m) for m in db.get_all_members()}
    
    def upgrade_member(self, user_id: int, tier: str) -> UserMembership:
        db.upgrade_membership(user_id, tier)
        return self.get_member(user_id)
    
    def downgrade_member(self, user_id: int) -> UserMembership:
        # Turunkan ke free: kosongkan expires_at, TAPI pertahankan total_downloads,
        # history, referral (set_membership sekarang preserve kolom tak dikirim).
        db.set_membership(user_id, "free", expires_at=None)
        return self.get_member(user_id)

    def set_tier(self, user_id: int, tier: str, duration_days: Optional[int] = None):
        # Set tier manual dari admin. Pakai upgrade_membership agar expires_at
        # dihitung sesuai durasi tier + reminder_sent di-reset. total_downloads
        # & history TETAP (upgrade_membership meneruskan nilai existing).
        # duration_days diteruskan agar admin bisa set custom hari (mis. 90).
        if tier == MembershipTier.FREE:
            return self.downgrade_member(user_id)
        db.upgrade_membership(user_id, tier, duration_days=duration_days)
        return self.get_member(user_id)

    def use_download(self, user_id: int) -> bool:
        return db.record_download(user_id).get("consumed", False)

    def add_quota(self, user_id: int, amount: int):
        # Tambah kuota bonus untuk user (dipakai via ember referral, permanen).
        db.add_referral_quota(user_id, amount)
        return self.get_member(user_id)

    def set_quota(self, user_id: int, amount: int):
        # Set kuota bonus referral ke nilai absolut (admin override).
        db.set_referral_quota(user_id, amount)
        return self.get_member(user_id)

# Global instance
membership_manager = MembershipManager()

# ================= QUEUE =================

@dataclass
class QueueItem:
    """Item dalam antrian download."""
    user_id: int
    username: str
    url: str
    status_message: Message
    download_dir: str
    request_id: str = ""
    chat_id: Optional[int] = None
    # Ember kuota yang di-reserve saat enqueue ("member"/"referral"). Dipakai
    # worker untuk refund_download() bila download gagal. None = belum/tak reserve.
    quota_bucket: Optional[str] = None

class DownloadQueue:
    """Antrian download.

    Aman untuk banyak consumer (satu per worker). `_lock` memastikan dua worker
    tidak mengambil item yang sama saat remove_first() dipanggil bersamaan.
    `is_processing` disisakan untuk kompatibilitas tapi TIDAK lagi jadi gembok
    tunggal — paralelisme diatur oleh jumlah consumer (WORKER_COUNT).
    """

    def __init__(self):
        self._queue = deque()
        self.is_processing = False
        self._lock = asyncio.Lock()

    def add(self, item: QueueItem):
        self._queue.append(item)

    def add_front(self, item: QueueItem):
        """Kembalikan item ke DEPAN antrian (dipakai saat worker di-cancel di
        tengah proses agar request user tidak hilang & posisi awalnya terjaga).
        Sinkron & tanpa lock: appendleft pada deque bersifat atomik, dan dipanggil
        dari jalur cancel yang tak bisa menunggu await lock."""
        self._queue.appendleft(item)

    async def remove_first(self) -> Optional[QueueItem]:
        # Lock: cegah dua worker mengambil item yang sama (race condition).
        async with self._lock:
            if self._queue:
                return self._queue.popleft()
            return None
    
    async def get_all_items(self) -> list:
        return list(self._queue)
    
    def get_total(self) -> int:
        return len(self._queue)
    
    def has_user_request(self, user_id: int) -> bool:
        return any(item.user_id == user_id for item in self._queue)

    # Alias kompatibilitas — beberapa pemanggil pakai nama ini.
    def user_has_pending_request(self, user_id: int) -> bool:
        return self.has_user_request(user_id)
    
    def get_user_queue_count(self, user_id: int) -> int:
        return sum(1 for item in self._queue if item.user_id == user_id)
    
    def get_user_position(self, user_id: int) -> int:
        for i, item in enumerate(self._queue):
            if item.user_id == user_id:
                return i + 1
        return 0

# Global instance
download_queue = DownloadQueue()

# ================= BOT DATA (Compat) =================

class BotData:
    """Bot state data — compatibility wrapper dengan dynamic attribute access."""
    
    def __init__(self):
        # Tidak seed cookie dari config lagi — sumber cookie adalah DB
        # (bot_state: 'cookie_session'/'cookie_ubtc'), diakses via __getattr__.
        pass

    def __getattr__(self, name: str):
        """Dynamically fetch state from database."""
        value = db.get_bot_state(name)
        if value is None:
            # Return sensible defaults
            if name.startswith('stats_'):
                return 0
            return None
        # Auto-convert booleans
        if value == '1':
            return True
        if value == '0':
            return False
        return value

    def __setattr__(self, name: str, value):
        """Dynamically save state to database (termasuk cookie_session/cookie_ubtc,
        sehingga cookie yang di-set admin PERSISTEN antar-restart)."""
        db.set_bot_state(name, str(value) if value is not None else '')
    
    def save(self):
        pass
    
    def get_user_count(self) -> int:
        stats = db.get_stats()
        return stats["total_users"]
    
    def get_user_lang(self, user_id: int) -> str:
        return db.get_user_language(user_id)
    
    def set_user_lang(self, user_id: int, lang: str):
        db.set_user_language(user_id, lang)
    
    def register_user(self, user_id: int, username: str, first_name: str):
        db.register_user(user_id, username, first_name)

    def add_user(self, user_id: int, username: str, first_name: str = "") -> bool:
        """Daftar user; kembalikan True kalau user BARU (belum pernah ada).
        Compat: dipakai handlers.py untuk deteksi user baru → notif admin."""
        is_new = db.get_user(user_id) is None
        db.register_user(user_id, username, first_name or username or str(user_id))
        return is_new

    def get_all_user_ids(self) -> list:
        """Semua user_id terdaftar (compat broadcast admin.py)."""
        return [u["user_id"] for u in db.get_all_users()]
    
    def get_registered_users(self) -> Dict:
        users = db.get_all_users()
        return {str(u['user_id']): {
            'username': u.get('username', ''),
            'first_name': u.get('first_name', ''),
            'first_seen': u.get('first_seen', ''),
            'language': u.get('language', 'id'),
        } for u in users}
    
    @property
    def registered_users(self):
        return self.get_registered_users()
    
    @property
    def banned_users(self):
        users = db.get_all_users()
        return {str(u['user_id']): {'banned_at': '', 'reason': 'admin'}
                for u in users if u.get('is_banned')}
    
    def reset_daily_stats(self):
        # Reset daily stats at midnight (handled by cron)
        pass

# Global instance
bot_data = BotData()

# ================= HELPERS =================

def normalize_scribd_url(url: str) -> str:
    """Normalize URL Scribd."""
    if not url.startswith("http"):
        url = "https://" + url
    return url.split("?")[0]

def extract_doc_id(url: str) -> Optional[str]:
    """Extract document ID dari URL Scribd."""
    patterns = [
        r"/doc/(\d+)",
        r"/document/(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None

def is_scribd_link(text: str) -> bool:
    """Cek apakah text adalah link Scribd."""
    patterns = [
        r"scribd\.com/doc/\d+",
        r"scribd\.com/document/\d+",
    ]
    return any(re.search(p, text) for p in patterns)
