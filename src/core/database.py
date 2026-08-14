"""
SQLite Database Layer
=====================
Menggantikan JSON file persistence dengan SQLite untuk:
- Concurrent access aman (WAL mode)
- Query efisien (index, WHERE clause)
- Tidak perlu tulis ulang seluruh file tiap operasi
- Mendukung 10k+ member tanpa I/O bottleneck
"""

import os
import sqlite3
import json
import time
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, List
from contextlib import contextmanager

from src.paths import DATA_DIR

logger = logging.getLogger(__name__)

# Sentinel "jangan-sentuh" untuk set_membership: bedakan "argumen tidak dikirim"
# (pertahankan nilai DB) dari "kirim nilai eksplisit termasuk 0/None/''".
_KEEP = object()


class Database:
    """SQLite database manager dengan connection pooling via thread-local."""

    def __init__(self, db_path: str = "bot_data.db"):
        self.db_path = db_path
        self._local = threading.local()
        self._lock = threading.RLock()
        self._init_db()

    @staticmethod
    def _is_locked_error(exc: Exception) -> bool:
        """True jika error SQLite karena DB terkunci/sibuk (layak di-retry)."""
        if not isinstance(exc, sqlite3.OperationalError):
            return False
        msg = str(exc).lower()
        return "locked" in msg or "busy" in msg

    @staticmethod
    def _today_wib() -> str:
        """Tanggal hari ini dalam WIB (YYYY-MM-DD).

        Kuota harian reset jam 00:00 WIB (dijadwalkan scheduler). Memakai WIB —
        bukan waktu server — agar batas hari konsisten dengan reset itu.
        """
        from src.core.config import TIMEZONE_OFFSET
        wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
        return datetime.now(wib).strftime("%Y-%m-%d")

    @staticmethod
    def _now_wib() -> datetime:
        """Waktu sekarang sebagai datetime tz-aware WIB (UTC+TIMEZONE_OFFSET).

        Server bisa berjalan di zona apa saja (produksi = UTC); helper ini
        menjamin semua perbandingan/penulisan expiry memakai WIB agar konsisten
        dengan cara string waktu dibaca kembali (lihat _parse_wib).
        """
        from src.core.config import TIMEZONE_OFFSET
        wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
        return datetime.now(timezone.utc).astimezone(wib)

    @staticmethod
    def _parse_wib(s: str) -> datetime:
        """Parse string '%Y-%m-%d %H:%M:%S' sebagai waktu WIB (tz-aware).

        String expiry disimpan tanpa offset; secara konvensi maknanya WIB.
        Menandai tzinfo=WIB membuatnya bisa dibandingkan langsung dgn _now_wib().
        """
        from src.core.config import TIMEZONE_OFFSET
        wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=wib)

    @contextmanager
    def _connect(self):
        """Thread-local connection dengan auto-commit/rollback.

        Catatan lock: koneksi dibuka dengan timeout=30 + WAL, jadi SQLite sudah
        busy-wait otomatis saat DB terkunci. Retry di bawah adalah lapisan EKSTRA
        khusus untuk commit yang tetap gagal 'database is locked' (mis. checkpoint
        WAL bentrok di beban tinggi) — coba ulang commit beberapa kali dengan
        backoff pendek sebelum menyerah, tanpa mengubah API method mana pun.
        """
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            self._local.conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=30
            )
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA synchronous=NORMAL")

        try:
            yield self._local.conn
            # Commit dengan retry bila DB terkunci (maks 3x, backoff 0.1/0.2/0.4s)
            last_exc = None
            for attempt in range(1, 4):
                try:
                    self._local.conn.commit()
                    last_exc = None
                    break
                except sqlite3.OperationalError as e:
                    if not self._is_locked_error(e) or attempt == 3:
                        raise
                    last_exc = e
                    delay = 0.1 * (2 ** (attempt - 1))
                    logger.warning(
                        f"DB commit terkunci (percobaan {attempt}/3): {e} — retry {delay:.1f}s"
                    )
                    time.sleep(delay)
            if last_exc is not None:
                raise last_exc
        except Exception:
            try:
                self._local.conn.rollback()
            except Exception:
                pass
            raise

    def _init_db(self):
        """Inisialisasi skema database dan migrate data lama jika ada."""
        with self._lock:
            with self._connect() as conn:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS users (
                        user_id INTEGER PRIMARY KEY,
                        username TEXT,
                        first_name TEXT,
                        first_seen TEXT DEFAULT (datetime('now')),
                        is_banned INTEGER DEFAULT 0,
                        ban_reason TEXT,
                        language TEXT DEFAULT 'id'
                    );

                    CREATE TABLE IF NOT EXISTS memberships (
                        user_id INTEGER PRIMARY KEY,
                        tier TEXT DEFAULT 'free',
                        expires_at TEXT,
                        download_count INTEGER DEFAULT 0,
                        download_date TEXT,
                        total_downloads INTEGER DEFAULT 0,
                        download_history TEXT DEFAULT '[]',
                        reminder_sent INTEGER DEFAULT 0,
                        FOREIGN KEY (user_id) REFERENCES users(user_id)
                    );

                    CREATE TABLE IF NOT EXISTS payments (
                        invoice_id TEXT PRIMARY KEY,
                        user_id INTEGER,
                        tier TEXT,
                        amount INTEGER,
                        total_payment INTEGER,
                        qris_url TEXT,
                        qris_string TEXT,
                        status TEXT DEFAULT 'pending',
                        created_at TEXT,
                        expires_at TEXT,
                        paid_at TEXT,
                        raw_response TEXT,
                        FOREIGN KEY (user_id) REFERENCES users(user_id)
                    );

                    CREATE TABLE IF NOT EXISTS bot_state (
                        key TEXT PRIMARY KEY,
                        value TEXT
                    );

                    CREATE TABLE IF NOT EXISTS products (
                        id TEXT PRIMARY KEY,
                        name TEXT,
                        price INTEGER DEFAULT 0,
                        description TEXT,
                        active INTEGER DEFAULT 1,
                        stock TEXT DEFAULT '[]',
                        sold_count INTEGER DEFAULT 0,
                        created_at TEXT,
                        qty_discounts TEXT DEFAULT '[]'
                    );

                    CREATE TABLE IF NOT EXISTS shop_orders (
                        invoice_id TEXT PRIMARY KEY,
                        product_id TEXT,
                        product_name TEXT,
                        quantity INTEGER DEFAULT 1,
                        total INTEGER DEFAULT 0,
                        user_id INTEGER,
                        chat_id INTEGER,
                        status TEXT DEFAULT 'pending',
                        created_at TEXT,
                        delivered_at TEXT,
                        items TEXT DEFAULT '[]'
                    );

                    CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);
                    CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status);
                    CREATE INDEX IF NOT EXISTS idx_memberships_tier ON memberships(tier);
                    CREATE INDEX IF NOT EXISTS idx_users_banned ON users(is_banned);
                    CREATE INDEX IF NOT EXISTS idx_shop_orders_status ON shop_orders(status);
                """)

                # Migrasi kolom tambahan (idempotent) untuk DB lama yang sudah ada
                self._add_column_if_missing(conn, "payments", "gateway_signature", "TEXT")

                # Referral + free tier lifetime (idempotent, aman untuk DB lama)
                self._add_column_if_missing(conn, "memberships", "referral_quota", "INTEGER DEFAULT 0")
                self._add_column_if_missing(conn, "memberships", "referral_used", "INTEGER DEFAULT 0")
                # referral_earned: bagian referral_quota yang berasal dari referral
                # (bukan bonus admin). Dipisah agar credit_referral menambah DELTA
                # dan TIDAK menimpa bonus admin (add_referral_quota). Lihat #9.
                self._add_column_if_missing(conn, "memberships", "referral_earned", "INTEGER DEFAULT 0")
                self._add_column_if_missing(conn, "users", "referred_by", "INTEGER")
                self._add_column_if_missing(conn, "users", "referral_count", "INTEGER DEFAULT 0")

                # Backfill referral_earned SEKALI untuk DB lama: asumsikan
                # referral_quota yang ada sudah memuat porsi hasil referral, jadi
                # set referral_earned = min(referral_quota, referral_count // PER).
                # Tanpa ini, credit_referral pertama pasca-upgrade akan meng-add
                # ulang seluruh porsi earned (double-count).
                self._backfill_referral_earned(conn)

            # Migrasi data lama dari JSON jika ada
            self._migrate_from_json(conn)

    def _add_column_if_missing(self, conn: sqlite3.Connection, table: str, column: str, col_type: str):
        """Tambah kolom ke tabel jika belum ada (idempotent, aman untuk DB lama)."""
        try:
            cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if column not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
                logger.info(f"✅ Kolom '{column}' ditambahkan ke tabel '{table}'")
        except Exception as e:
            logger.error(f"Gagal tambah kolom {column} ke {table}: {e}")

    def _backfill_referral_earned(self, conn: sqlite3.Connection):
        """Isi kolom referral_earned SEKALI untuk DB lama (idempotent via flag).

        referral_earned = porsi referral_quota yang berasal dari referral (bukan
        bonus admin). Untuk DB lama kita tak bisa memisahkan retroaktif, jadi
        pakai asumsi konservatif: earned = min(referral_quota, count // PER).
        Ini membuat delta credit_referral berikutnya = 0 sampai ambang baru
        tercapai, sehingga bonus admin yang sudah ada tidak ter-double-count.
        """
        try:
            done = conn.execute(
                "SELECT value FROM bot_state WHERE key = 'referral_earned_backfilled'"
            ).fetchone()
            if done and done["value"] == "1":
                return
            per = self.REFERRALS_PER_QUOTA
            # earned = MIN(referral_quota, referral_count // per) per user.
            conn.execute("""
                UPDATE memberships
                SET referral_earned = MIN(
                    COALESCE(referral_quota, 0),
                    COALESCE((
                        SELECT referral_count FROM users
                        WHERE users.user_id = memberships.user_id
                    ), 0) / ?
                )
            """, (per,))
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('referral_earned_backfilled', '1')
                ON CONFLICT(key) DO UPDATE SET value = '1'
            """)
            conn.commit()
            logger.info("✅ Backfill referral_earned selesai (sekali jalan)")
        except Exception as e:
            logger.error(f"Gagal backfill referral_earned: {e}")

    def _migrate_from_json(self, conn: sqlite3.Connection):
        """Migrasi data dari file JSON lama ke SQLite.

        Hanya jalan SEKALI: setelah sukses, flag 'migrated_from_json' disimpan
        di bot_state. Restart berikutnya di-skip supaya data JSON lama TIDAK
        menimpa perubahan yang sudah tersimpan di SQLite (mis. member yang
        upgrade setelah migrasi pertama). File JSON boleh dibiarkan di folder.
        """
        already = conn.execute(
            "SELECT value FROM bot_state WHERE key = 'migrated_from_json'"
        ).fetchone()
        if already and already["value"] == "1":
            logger.info("ℹ️ Migrasi JSON di-skip (sudah pernah dilakukan)")
            return

        # Migrasi bot_data.json
        _bot_data_json = os.path.join(DATA_DIR, "bot_data.json")
        if os.path.exists(_bot_data_json):
            try:
                with open(_bot_data_json, "r") as f:
                    data = json.load(f)

                for key, value in data.items():
                    if key == "registered_users":
                        continue  # Ditangani di bawah
                    conn.execute(
                        "INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)",
                        (key, json.dumps(value) if not isinstance(value, str) else value)
                    )

                users = data.get("registered_users", {})
                for uid_str, info in users.items():
                    conn.execute("""
                        INSERT OR IGNORE INTO users (user_id, username, first_name, first_seen, language)
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        int(uid_str),
                        info.get("username", ""),
                        info.get("first_name", info.get("first_name", "")),
                        info.get("first_seen", datetime.now().isoformat()),
                        info.get("language", "id")
                    ))

                logger.info(f"✅ Migrasi bot_data.json: {len(users)} users")
            except Exception as e:
                logger.error(f"Migrasi bot_data.json gagal: {e}")

        # Migrasi membership_data.json
        _membership_json = os.path.join(DATA_DIR, "membership_data.json")
        if os.path.exists(_membership_json):
            try:
                with open(_membership_json, "r") as f:
                    data = json.load(f)

                for uid_str, m in data.items():
                    conn.execute("""
                        INSERT OR REPLACE INTO memberships
                        (user_id, tier, expires_at, download_count, download_date, total_downloads, download_history)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (
                        int(uid_str),
                        m.get("tier", "free"),
                        m.get("expires_at"),
                        m.get("download_count", 0),
                        m.get("download_date", ""),
                        m.get("total_downloads", 0),
                        json.dumps(m.get("download_history", []))
                    ))

                logger.info(f"✅ Migrasi membership_data.json: {len(data)} members")
            except Exception as e:
                logger.error(f"Migrasi membership_data.json gagal: {e}")

        # Migrasi payment_data.json
        _payment_json = os.path.join(DATA_DIR, "payment_data.json")
        if os.path.exists(_payment_json):
            try:
                with open(_payment_json, "r") as f:
                    data = json.load(f)

                payments = data.get("payments", {})
                for inv_id, p in payments.items():
                    conn.execute("""
                        INSERT OR REPLACE INTO payments
                        (invoice_id, user_id, tier, amount, total_payment, qris_url, qris_string,
                         status, created_at, expires_at, paid_at, raw_response)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        inv_id,
                        p.get("user_id"),
                        p.get("tier"),
                        p.get("amount"),
                        p.get("total_payment"),
                        p.get("qris_url"),
                        p.get("qris_string"),
                        p.get("status", "pending"),
                        p.get("created_at"),
                        p.get("expires_at"),
                        p.get("paid_at"),
                        p.get("raw_response")
                    ))

                logger.info(f"✅ Migrasi payment_data.json: {len(payments)} payments")
            except Exception as e:
                logger.error(f"Migrasi payment_data.json gagal: {e}")

        # Migrasi products.json (katalog shop + order)
        _products_json = os.path.join(DATA_DIR, "products.json")
        if os.path.exists(_products_json):
            try:
                with open(_products_json, "r", encoding="utf-8") as f:
                    data = json.load(f)

                products = data.get("products", {})
                for pid, p in products.items():
                    conn.execute("""
                        INSERT OR IGNORE INTO products
                        (id, name, price, description, active, stock, sold_count, created_at, qty_discounts)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        pid,
                        json.dumps(p.get("name", ""), ensure_ascii=False),
                        p.get("price", 0),
                        json.dumps(p.get("description", ""), ensure_ascii=False),
                        1 if p.get("active", True) else 0,
                        json.dumps(p.get("stock", []), ensure_ascii=False),
                        p.get("sold_count", 0),
                        p.get("created_at", ""),
                        json.dumps(p.get("qty_discounts", []), ensure_ascii=False),
                    ))

                orders = data.get("orders", {})
                for inv_id, o in orders.items():
                    conn.execute("""
                        INSERT OR IGNORE INTO shop_orders
                        (invoice_id, product_id, product_name, quantity, total, user_id,
                         chat_id, status, created_at, delivered_at, items)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        inv_id,
                        o.get("product_id"),
                        o.get("product_name"),
                        o.get("quantity", 1),
                        o.get("total", 0),
                        o.get("user_id"),
                        o.get("chat_id"),
                        o.get("status", "pending"),
                        o.get("created_at"),
                        o.get("delivered_at"),
                        json.dumps(o.get("items", []), ensure_ascii=False),
                    ))

                logger.info(f"✅ Migrasi products.json: {len(products)} produk, {len(orders)} order")
            except Exception as e:
                logger.error(f"Migrasi products.json gagal: {e}")

        # Tandai migrasi selesai — restart berikutnya tidak akan mengulang.
        conn.execute(
            "INSERT OR REPLACE INTO bot_state (key, value) VALUES ('migrated_from_json', '1')"
        )
        logger.info("✅ Migrasi JSON selesai — flag disimpan, tidak akan diulang")

    # ==================== USER OPERATIONS ====================

    def register_user(self, user_id: int, username: str, first_name: str, language: str = "id"):
        """Daftar user baru atau update existing."""
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO users (user_id, username, first_name, first_seen, language)
                VALUES (?, ?, ?, datetime('now'), ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name,
                    language = excluded.language
            """, (user_id, username, first_name, language))

    def get_user(self, user_id: int) -> Optional[Dict]:
        """Ambil data user."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_all_users(self) -> List[Dict]:
        """Ambil semua user."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM users").fetchall()
            return [dict(r) for r in rows]

    def get_all_members(self) -> List[Dict]:
        """Ambil semua member dengan membership data."""
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT m.*, u.username 
                   FROM memberships m
                   LEFT JOIN users u ON m.user_id = u.user_id"""
            ).fetchall()
            
            members = []
            for row in rows:
                d = dict(row)
                d["download_history"] = json.loads(d["download_history"] or "[]")
                # Add reminder_sent field (default 0 if not exists)
                if "reminder_sent" not in d or d.get("reminder_sent") is None:
                    d["reminder_sent"] = 0
                members.append(d)

            return members

    # ==================== SHOP OPERATIONS ====================

    @staticmethod
    def _decode_product(row: dict) -> dict:
        """JSON-decode field name/description/stock/qty_discounts pada row produk."""
        d = dict(row)
        for k in ("name", "description"):
            raw = d.get(k)
            try:
                d[k] = json.loads(raw) if raw not in (None, "") else ""
            except (TypeError, ValueError):
                d[k] = raw or ""
        for k in ("stock", "qty_discounts"):
            try:
                d[k] = json.loads(d.get(k) or "[]")
            except (TypeError, ValueError):
                d[k] = []
        d["active"] = bool(d.get("active", 1))
        return d

    def get_all_products(self) -> List[Dict]:
        """Ambil semua produk (field kompleks sudah di-decode)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM products").fetchall()
            return [self._decode_product(dict(r)) for r in rows]

    def get_product(self, pid: str) -> Optional[Dict]:
        """Ambil satu produk by id."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
            return self._decode_product(dict(row)) if row else None

    def upsert_product(self, pid: str, name, price: int, description,
                       active: bool = True, stock=None, sold_count: int = 0,
                       created_at: str = "", qty_discounts=None):
        """Insert/replace produk. name/description bisa dict, stock/qty_discounts list."""
        with self._connect() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO products
                (id, name, price, description, active, stock, sold_count, created_at, qty_discounts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                pid,
                json.dumps(name, ensure_ascii=False),
                int(price or 0),
                json.dumps(description, ensure_ascii=False),
                1 if active else 0,
                json.dumps(stock or [], ensure_ascii=False),
                int(sold_count or 0),
                created_at or "",
                json.dumps(qty_discounts or [], ensure_ascii=False),
            ))

    def delete_product(self, pid: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM products WHERE id = ?", (pid,))
            return cur.rowcount > 0

    def get_all_orders(self) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM shop_orders").fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["items"] = json.loads(d.get("items") or "[]")
                except (TypeError, ValueError):
                    d["items"] = []
                result.append(d)
            return result

    def get_order(self, inv_id: str) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shop_orders WHERE invoice_id = ?", (inv_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["items"] = json.loads(d.get("items") or "[]")
            except (TypeError, ValueError):
                d["items"] = []
            return d

    def upsert_order(self, inv_id: str, data: dict):
        """Insert/replace order shop. `items` (list) di-JSON-encode."""
        with self._connect() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO shop_orders
                (invoice_id, product_id, product_name, quantity, total, user_id,
                 chat_id, status, created_at, delivered_at, items)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                inv_id,
                data.get("product_id"),
                data.get("product_name"),
                data.get("quantity", 1),
                data.get("total", 0),
                data.get("user_id"),
                data.get("chat_id"),
                data.get("status", "pending"),
                data.get("created_at"),
                data.get("delivered_at"),
                json.dumps(data.get("items", []), ensure_ascii=False),
            ))

    def delete_order(self, inv_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM shop_orders WHERE invoice_id = ?", (inv_id,))
            return cur.rowcount > 0


    def ban_user(self, user_id: int, reason: str = "admin"):
        """Ban user."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET is_banned = 1, ban_reason = ? WHERE user_id = ?",
                (reason, user_id)
            )

    def unban_user(self, user_id: int):
        """Unban user."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET is_banned = 0, ban_reason = NULL WHERE user_id = ?",
                (user_id,)
            )

    def is_banned(self, user_id: int) -> bool:
        """Cek apakah user di-ban."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT is_banned FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            # bool(): user tak dikenal (row None) → False, bukan None. Mencegah
            # pemanggil yang membandingkan `== False`/`is False` meleset. (#16)
            return bool(row and row["is_banned"] == 1)

    def set_user_language(self, user_id: int, language: str):
        """Set bahasa user."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET language = ? WHERE user_id = ?",
                (language, user_id)
            )

    def get_user_language(self, user_id: int) -> str:
        """Ambil bahasa user."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT language FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row["language"] if row else "id"

    # ==================== MEMBERSHIP OPERATIONS ====================

    def get_membership(self, user_id: int) -> Optional[Dict]:
        """Ambil membership user."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM memberships WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row:
                d = dict(row)
                d["download_history"] = json.loads(d["download_history"] or "[]")
                return d
            return None

    def set_membership(self, user_id: int, tier: str, expires_at: str = _KEEP,
                       download_count: int = _KEEP, download_date: str = _KEEP,
                       total_downloads: int = _KEEP, download_history: list = _KEEP,
                       referral_quota: int = _KEEP, referral_used: int = _KEEP):
        """Set/update membership user.

        POLA PRESERVE untuk SEMUA kolom data: parameter yang tidak dikirim
        pemanggil (default sentinel _KEEP) TIDAK ditimpa — nilai existing di DB
        dipertahankan. Ini penting karena set_membership adalah UPSERT yang
        menulis semua kolom; tanpa preserve, memanggilnya hanya dengan (user_id,
        tier) akan ME-RESET total_downloads/download_count/history ke default.
        Yang WAJIB selalu ada hanya user_id & tier. Untuk benar-benar mengosongkan
        sebuah kolom, kirim nilai eksplisit (mis. download_count=0).
        """
        existing = self.get_membership(user_id) or {}

        def _pick(val, key, fallback):
            return (existing.get(key, fallback) if existing else fallback) if val is _KEEP else val

        expires_at      = _pick(expires_at, "expires_at", None)
        download_count  = _pick(download_count, "download_count", 0)
        download_date   = _pick(download_date, "download_date", "")
        total_downloads = _pick(total_downloads, "total_downloads", 0)
        referral_quota  = _pick(referral_quota, "referral_quota", 0)
        referral_used   = _pick(referral_used, "referral_used", 0)
        if download_history is _KEEP:
            download_history = existing.get("download_history", []) if existing else []

        with self._connect() as conn:
            conn.execute("""
                INSERT INTO memberships
                (user_id, tier, expires_at, download_count, download_date, total_downloads, download_history, referral_quota, referral_used)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    tier = excluded.tier,
                    expires_at = excluded.expires_at,
                    download_count = excluded.download_count,
                    download_date = excluded.download_date,
                    total_downloads = excluded.total_downloads,
                    download_history = excluded.download_history,
                    referral_quota = excluded.referral_quota,
                    referral_used = excluded.referral_used
            """, (
                user_id, tier, expires_at, download_count, download_date,
                total_downloads, json.dumps(download_history or []), referral_quota, referral_used
            ))

    def get_membership_tier(self, user_id: int) -> str:
        """Ambil tier membership (otomatis downgrade ke free jika expired)."""
        m = self.get_membership(user_id)
        if not m:
            return "free"
        if m["tier"] != "free" and m["expires_at"]:
            expires = self._parse_wib(m["expires_at"])
            if self._now_wib() > expires:
                return "free"
        return m["tier"]

    def upgrade_membership(self, user_id: int, tier: str,
                           duration_days: Optional[int] = None) -> Optional[Dict]:
        """Upgrade membership user ke tier baru.

        duration_days: jika diisi (admin set custom hari), pakai nilai ini.
        Jika None, pakai durasi default tier dari MEMBERSHIP_DURATION.
        """
        from src.core.config import MEMBERSHIP_DURATION
        duration = duration_days if duration_days is not None else MEMBERSHIP_DURATION.get(tier, 1)
        expires_at = self._now_wib() + timedelta(days=duration)

        existing = self.get_membership(user_id)
        if existing:
            # Perpanjangan dari expiry sekarang jika belum expired
            if existing["expires_at"] and existing["tier"] != "free":
                current_expires = self._parse_wib(existing["expires_at"])
                if current_expires > self._now_wib():
                    expires_at = current_expires + timedelta(days=duration)
        
        self.set_membership(
            user_id=user_id,
            tier=tier,
            expires_at=expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            download_count=0,
            download_date="",
            total_downloads=existing["total_downloads"] if existing else 0,
            download_history=existing.get("download_history", []) if existing else [],
        )
        # Reset penanda reminder renewal (bitmask) saat membership diperpanjang,
        # supaya siklus baru dapat kirim reminder H-3/H-1/H-0 lagi dari awal.
        with self._connect() as conn:
            conn.execute(
                "UPDATE memberships SET reminder_sent = 0 WHERE user_id = ?",
                (user_id,)
            )
            conn.commit()
        return self.get_membership(user_id)

    def record_download(self, user_id: int) -> dict:
        """Konsumsi 1 kuota download untuk user (model dua-ember).

        Konsumsi kuota MEMBER (harian/free-lifetime) DULU, baru kuota REFERRAL.
        - Kuota member habis reset tiap hari (tier berbayar) → pakai selagi ada.
        - Kuota referral (referral_quota - referral_used) lifetime → simpan selama
          mungkin, hanya dipakai saat kuota member sudah nol.

        Dipanggil saat ENQUEUE (reserve), bukan setelah upload. Kalau download
        gagal, panggil refund_download(user_id, bucket) untuk mengembalikan.

        Return dict:
          {"consumed": True,  "bucket": "member"|"referral"}  → kuota dipotong
          {"consumed": False, "bucket": None}                 → tak ada kuota / no member
        total_downloads HANYA naik saat consumed=True (statistik + lifetime free).
        """
        from src.core.config import DOWNLOAD_LIMITS
        m = self.get_membership(user_id)
        if not m:
            return {"consumed": False, "bucket": None}

        today = self._today_wib()
        download_count = m.get("download_count", 0) or 0
        download_date = m.get("download_date", "")
        if download_date != today:
            download_count = 0
            download_date = today

        total_downloads = m.get("total_downloads", 0) or 0
        referral_quota = m.get("referral_quota", 0) or 0
        referral_used = m.get("referral_used", 0) or 0

        # Tier efektif (downgrade ke free bila paket expired)
        tier = m["tier"]
        if tier != "free" and m.get("expires_at"):
            expires = self._parse_wib(m["expires_at"])
            if self._now_wib() > expires:
                tier = "free"

        # Sisa ember MEMBER sebelum download ini
        if tier == "free":
            free_member_used = max(0, total_downloads - referral_used)
            member_sisa = max(0, 1 - free_member_used)
        else:
            limit = DOWNLOAD_LIMITS.get(tier, 1)
            member_sisa = max(0, limit - download_count)

        if member_sisa > 0:
            # Pakai ember member. Free tidak memakai download_count untuk kuota
            # (jatahnya lifetime, dilacak lewat total_downloads - referral_used).
            bucket = "member"
            if tier != "free":
                download_count += 1
        elif (referral_quota - referral_used) > 0:
            # Ember member habis → pakai ember referral (lifetime)
            bucket = "referral"
            referral_used += 1
        else:
            # Tak ada kuota manapun. Sebagai reserve-at-enqueue, TOLAK di sini
            # (jangan naikkan total_downloads) supaya limit benar-benar ditegakkan.
            return {"consumed": False, "bucket": None}

        total_downloads += 1

        self.set_membership(
            user_id=user_id,
            tier=m["tier"],
            expires_at=m["expires_at"],
            download_count=download_count,
            download_date=download_date,
            total_downloads=total_downloads,
            download_history=m.get("download_history", []),
            referral_used=referral_used,
        )
        return {"consumed": True, "bucket": bucket}

    def refund_download(self, user_id: int, bucket: Optional[str]) -> bool:
        """Kembalikan 1 kuota yang tadi di-reserve oleh record_download().

        Dipanggil bila download GAGAL setelah kuota dipotong di enqueue.
        Membalik efek sesuai ember:
          - "member"   → turunkan download_count (hanya tier berbayar; free tak
                         memakai download_count) bila download_date masih hari ini.
          - "referral" → turunkan referral_used.
        total_downloads selalu diturunkan (karena record_download menaikkannya
        saat consumed=True). Semua pakai guard max(0, ...) agar tak pernah negatif.
        Return True jika ada perubahan tersimpan.
        """
        if bucket not in ("member", "referral"):
            return False
        m = self.get_membership(user_id)
        if not m:
            return False

        today = self._today_wib()
        download_count = m.get("download_count", 0) or 0
        download_date = m.get("download_date", "")
        total_downloads = m.get("total_downloads", 0) or 0
        referral_used = m.get("referral_used", 0) or 0

        # Tier efektif (samakan dgn record_download untuk memutuskan free vs paid)
        tier = m["tier"]
        if tier != "free" and m.get("expires_at"):
            expires = self._parse_wib(m["expires_at"])
            if self._now_wib() > expires:
                tier = "free"

        if bucket == "member":
            # Free tidak menaikkan download_count saat consume → jangan turunkan.
            # Untuk tier berbayar, hanya kurangi bila counter masih milik hari ini
            # (kalau sudah lewat tengah malam WIB, counter sudah 0/di-reset).
            if tier != "free" and download_date == today:
                download_count = max(0, download_count - 1)
        else:  # referral
            referral_used = max(0, referral_used - 1)

        total_downloads = max(0, total_downloads - 1)

        self.set_membership(
            user_id=user_id,
            tier=m["tier"],
            expires_at=m["expires_at"],
            download_count=download_count,
            download_date=download_date,
            total_downloads=total_downloads,
            download_history=m.get("download_history", []),
            referral_used=referral_used,
        )
        return True

    def add_to_history(self, user_id: int, file_name: str, url: str):
        """Tambah file ke history download user (max 5 terakhir)."""
        m = self.get_membership(user_id)
        if not m:
            return
        
        history = m.get("download_history", [])
        history.append({
            "file_name": file_name,
            "url": url,
            "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        if len(history) > 5:
            history = history[-5:]
        
        self.set_membership(
            user_id=user_id,
            tier=m["tier"],
            expires_at=m["expires_at"],
            download_count=m["download_count"],
            download_date=m["download_date"],
            total_downloads=m["total_downloads"],
            download_history=history,
        )

    # ==================== PAYMENT OPERATIONS ====================

    def create_payment(self, invoice_id: str, user_id: int, tier: str,
                       amount: int, total_payment: int, qris_url: str,
                       qris_string: str, status: str, created_at: str,
                       expires_at: str, raw_response: str = None,
                       gateway_signature: str = None):
        """Buat record payment baru."""
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO payments
                (invoice_id, user_id, tier, amount, total_payment, qris_url, qris_string,
                 status, created_at, expires_at, raw_response, gateway_signature)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                invoice_id, user_id, tier, amount, total_payment, qris_url, qris_string,
                status, created_at, expires_at, raw_response, gateway_signature
            ))

    def get_payment(self, invoice_id: str) -> Optional[Dict]:
        """Ambil data payment berdasarkan invoice_id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM payments WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_user_pending_payment(self, user_id: int) -> Optional[Dict]:
        """Ambil payment pending milik user."""
        with self._connect() as conn:
            row = conn.execute("""
                SELECT * FROM payments
                WHERE user_id = ? AND status = 'pending'
                ORDER BY created_at DESC LIMIT 1
            """, (user_id,)).fetchone()
            return dict(row) if row else None

    def get_pending_payments(self) -> List[Dict]:
        """Ambil SEMUA payment yang masih pending.

        Dipakai saat startup untuk mengisi ulang payment_manager (in-memory)
        agar invoice pending TIDAK hilang saat bot restart — webhook & polling
        fallback bisa menemukannya kembali dan menyelesaikan aktivasi."""
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT * FROM payments
                WHERE status = 'pending'
                ORDER BY created_at ASC
            """).fetchall()
            return [dict(r) for r in rows]

    def get_membership_summary(self) -> Dict:
        """Ringkasan penjualan MEMBERSHIP buat dashboard admin: {sold, revenue}.

        Sumber: tabel `payments` (KHUSUS membership; order shop ada di tabel
        terpisah `shop_orders`, jadi tak dobel-hitung). Hanya status 'completed'
        yang dihitung (benar-benar dibayar).
        - sold    = jumlah payment completed (berapa kali membership terjual).
        - revenue = SUM(amount) payment completed (total rupiah masuk).
        """
        with self._connect() as conn:
            row = conn.execute("""
                SELECT COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS rev
                FROM payments WHERE status = 'completed'
            """).fetchone()
            return {"sold": row["cnt"] or 0, "revenue": row["rev"] or 0}

    def complete_payment(self, invoice_id: str) -> bool:
        """Tandai payment sebagai completed."""
        with self._connect() as conn:
            cursor = conn.execute("""
                UPDATE payments SET status = 'completed', paid_at = datetime('now')
                WHERE invoice_id = ? AND status = 'pending'
            """, (invoice_id,))
            return cursor.rowcount > 0

    def revert_payment_pending(self, invoice_id: str) -> bool:
        """Kembalikan payment 'completed' → 'pending' (paid_at NULL).

        Dipakai bila aktivasi membership GAGAL setelah complete_payment():
        status dikembalikan agar poller (payment_auto_watcher) mencoba lagi di
        siklus berikutnya lewat guard idempoten status=='pending'.
        """
        with self._connect() as conn:
            cursor = conn.execute("""
                UPDATE payments SET status = 'pending', paid_at = NULL
                WHERE invoice_id = ? AND status = 'completed'
            """, (invoice_id,))
            return cursor.rowcount > 0

    def expire_payment(self, invoice_id: str) -> bool:
        """Tandai payment sebagai expired."""
        with self._connect() as conn:
            cursor = conn.execute("""
                UPDATE payments SET status = 'expired'
                WHERE invoice_id = ? AND status = 'pending'
            """, (invoice_id,))
            return cursor.rowcount > 0

    def cancel_payment(self, invoice_id: str) -> bool:
        """Batalkan payment."""
        with self._connect() as conn:
            cursor = conn.execute("""
                UPDATE payments SET status = 'cancelled'
                WHERE invoice_id = ? AND status = 'pending'
            """, (invoice_id,))
            return cursor.rowcount > 0

    def cleanup_old_payments(self, max_age_days: int = 7) -> int:
        """Hapus payment expired/cancelled yang sudah lewat max_age_days."""
        with self._connect() as conn:
            cutoff = (datetime.now() - timedelta(days=max_age_days)).isoformat()
            cursor = conn.execute("""
                DELETE FROM payments
                WHERE status IN ('expired', 'cancelled')
                AND created_at < ?
            """, (cutoff,))
            return cursor.rowcount

    def get_expired_pending_payments(self) -> List[Dict]:
        """Ambil payment pending yang sudah expired (untuk cleanup berkala)."""
        with self._connect() as conn:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            rows = conn.execute("""
                SELECT * FROM payments
                WHERE status = 'pending' AND expires_at < ?
            """, (now,)).fetchall()
            return [dict(r) for r in rows]

    # ==================== STATISTICS ====================

    def get_stats(self) -> Dict:
        """Ambil statistik bot."""
        with self._connect() as conn:
            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            banned_users = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_banned = 1"
            ).fetchone()[0]
            # expires_at disimpan dalam WIB; datetime('now') SQLite = UTC.
            # Bandingkan terhadap "sekarang" versi WIB agar hitungan member aktif akurat (B2).
            now_wib = self._now_wib().strftime("%Y-%m-%d %H:%M:%S")
            active_members = conn.execute("""
                SELECT COUNT(*) FROM memberships
                WHERE tier != 'free' AND expires_at > ?
            """, (now_wib,)).fetchone()[0]
            total_downloads = conn.execute(
                "SELECT SUM(total_downloads) FROM memberships"
            ).fetchone()[0] or 0
            pending_payments = conn.execute(
                "SELECT COUNT(*) FROM payments WHERE status = 'pending'"
            ).fetchone()[0]
            completed_payments = conn.execute(
                "SELECT COUNT(*) FROM payments WHERE status = 'completed'"
            ).fetchone()[0]

            return {
                "total_users": total_users,
                "banned_users": banned_users,
                "active_members": active_members,
                "total_downloads": total_downloads,
                "pending_payments": pending_payments,
                "completed_payments": completed_payments,
            }

    def update_stats(self, success: int = 0, failed: int = 0):
        """Update statistik harian & alltime."""
        with self._connect() as conn:
            # Daily stats
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('daily_success', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (success,))
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('daily_failed', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (failed,))
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('daily_total', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (success + failed,))

            # Alltime stats
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('alltime_success', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (success,))
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('alltime_failed', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (failed,))

    def increment_products_sold(self, qty: int = 1):
        """Tambah counter produk terjual (atomik) — dipakai shop saat delivery.
        Menulis ke key lama 'stats_products_sold' agar angka historis nyambung."""
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO bot_state (key, value) VALUES ('stats_products_sold', '0')
                ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + ?
            """, (qty,))

    def _state_int(self, conn, key: str) -> int:
        """Baca satu key bot_state sebagai int (0 kalau tak ada/invalid)."""
        row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
        if not row or row["value"] in (None, ""):
            return 0
        try:
            return int(float(row["value"]))
        except (TypeError, ValueError):
            return 0

    def get_download_stats(self) -> Dict:
        """Statistik download — DUA set jelas: DAILY & ALL-TIME.

        ATURAN (disepakati):
          DOKUMEN BERHASIL (all-time success) = SUM(total_downloads) semua member
            = "lifetime". Ini angka real dokumen yang berhasil terkirim ke member.
            (Sesudah aturan count baru, total_downloads HANYA naik bila file benar
             berhasil terkirim ke member — bukan sekadar ter-download dari Scribd.)
          FAILED (all-time) = semua kegagalan yang tercatat (gagal download Scribd,
            file kegedean, atau gagal upload ke member) = alltime_failed + stats_failed.
          RATE all-time = lifetime / (lifetime + failed_alltime).

          DAILY = counter harian (daily_success/daily_failed), reset 00:00 WIB.
            RATE daily = daily_success / (daily_success + daily_failed).

        Return dict punya sub-dict 'daily' & 'alltime', plus field lama (success,
        failed, lifetime, success_rate, total_alltime, products_sold) yang tetap
        dipertahankan agar pemanggil lama tidak pecah.
        """
        with self._connect() as conn:
            # ---- ALL-TIME ----
            # success = dokumen berhasil (SUM total_downloads semua member)
            lifetime = conn.execute(
                "SELECT COALESCE(SUM(total_downloads), 0) FROM memberships"
            ).fetchone()[0] or 0
            # failed all-time = semua kegagalan tercatat (baru + jadul JSON)
            at_failed = self._state_int(conn, "alltime_failed") + self._state_int(conn, "stats_failed")
            at_success = lifetime
            at_attempts = at_success + at_failed
            at_rate = (at_success / at_attempts * 100) if at_attempts > 0 else 100.0

            # ---- DAILY ----
            d_success = self._state_int(conn, "daily_success")
            d_failed = self._state_int(conn, "daily_failed")
            d_attempts = d_success + d_failed
            d_rate = (d_success / d_attempts * 100) if d_attempts > 0 else 100.0

            products_sold = self._state_int(conn, "stats_products_sold")

            daily = {
                "success": d_success,
                "failed": d_failed,
                "total": d_attempts,
                "rate": d_rate,
            }
            alltime = {
                "success": at_success,     # = lifetime (dokumen berhasil)
                "failed": at_failed,
                "total": at_attempts,
                "rate": at_rate,
            }

            return {
                # ---- set baru ----
                "daily": daily,
                "alltime": alltime,
                "products_sold": products_sold,
                # ---- field lama (compat, jangan dihapus) ----
                "success": at_success,
                "failed": at_failed,
                "lifetime": lifetime,
                "total_alltime": at_attempts,
                "success_rate": at_rate,
            }

    def get_quota_breakdown(self, user_id: int) -> Dict:
        """Rincian sisa kuota per ember (satu sumber kebenaran).

        Return {member_sisa, referral_sisa, total}.

        Ember MEMBER (harian / free-lifetime):
          - FREE: 1x SEUMUR HIDUP. Pelacak = bagian download yang bukan dari
            referral: free_member_used = total_downloads - referral_used.
          - DAILY/MONTHLY aktif: jatah harian per tier, reset tiap 00 WIB.
        Ember REFERRAL (lifetime, SEMUA tier):
          - sisa = referral_quota - referral_used. Numpuk (3 invite = +1),
            permanen sampai dipakai, tak hangus.
        Konsumsi (record_download) pakai ember member dulu, baru referral.
        """
        from src.core.config import DOWNLOAD_LIMITS
        m = self.get_membership(user_id)
        if not m:
            # User baru belum punya row: 1 kuota free lifetime, belum ada referral.
            return {"member_sisa": 1, "referral_sisa": 0, "total": 1}

        referral_quota = m.get("referral_quota", 0) or 0
        referral_used = m.get("referral_used", 0) or 0
        referral_sisa = max(0, referral_quota - referral_used)
        total_dl = m.get("total_downloads", 0) or 0

        tier = m["tier"]
        if tier != "free" and m["expires_at"]:
            expires = self._parse_wib(m["expires_at"])
            if self._now_wib() > expires:
                tier = "free"

        # Ember MEMBER
        if tier == "free":
            free_member_used = max(0, total_dl - referral_used)
            member_sisa = max(0, 1 - free_member_used)
        else:
            limit = DOWNLOAD_LIMITS.get(tier, 1)
            if m.get("download_date") != self._today_wib():
                member_sisa = limit  # hari baru → harian penuh
            else:
                member_sisa = max(0, limit - (m.get("download_count", 0) or 0))

        return {
            "member_sisa": member_sisa,
            "referral_sisa": referral_sisa,
            "total": member_sisa + referral_sisa,
        }

    def get_remaining_downloads(self, user_id: int) -> int:
        """TOTAL sisa download (member + referral). Lihat get_quota_breakdown."""
        return self.get_quota_breakdown(user_id)["total"]

    # ==================== REFERRAL ====================

    REFERRALS_PER_QUOTA = 3  # 3 referral berhasil = +1 kuota download

    def get_referral_stats(self, user_id: int) -> Dict:
        """Statistik referral user.

        Return: {referral_count, referral_quota, referral_used, referral_sisa,
                 referred_by}. referral_sisa = kuota referral yang masih bisa
                 dipakai (referral_quota - referral_used).
        """
        with self._connect() as conn:
            urow = conn.execute(
                "SELECT referred_by, referral_count FROM users WHERE user_id = ?",
                (user_id,)
            ).fetchone()
            mrow = conn.execute(
                "SELECT referral_quota, referral_used FROM memberships WHERE user_id = ?",
                (user_id,)
            ).fetchone()
        referral_count = (urow["referral_count"] if urow and urow["referral_count"] is not None else 0)
        referred_by = (urow["referred_by"] if urow else None)
        referral_quota = (mrow["referral_quota"] if mrow and mrow["referral_quota"] is not None else 0)
        referral_used = (mrow["referral_used"] if mrow and mrow["referral_used"] is not None else 0)
        return {
            "referral_count": referral_count,
            "referral_quota": referral_quota,
            "referral_used": referral_used,
            "referral_sisa": max(0, referral_quota - referral_used),
            "referred_by": referred_by,
        }

    def get_referral_leaderboard(self, limit: int = 5) -> List[Dict]:
        """Top pengajak referral global (referral_count terbanyak).

        Return list {user_id, username, referral_count}, urut turun, hanya yang
        referral_count > 0. Dipakai di halaman referral (Top N).
        """
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT user_id, username, referral_count
                FROM users
                WHERE COALESCE(referral_count, 0) > 0
                ORDER BY referral_count DESC, user_id ASC
                LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    def get_referral_rank(self, user_id: int) -> Dict:
        """Peringkat referral user ini secara global.

        Return {rank, referral_count, total_referrers}.
        - rank: peringkat 1-based (1 = paling banyak). 0 kalau user belum punya
          referral sama sekali (tidak masuk papan peringkat).
        - total_referrers: jumlah user yang punya minimal 1 referral.
        """
        with self._connect() as conn:
            my = conn.execute(
                "SELECT COALESCE(referral_count, 0) AS c FROM users WHERE user_id = ?",
                (user_id,)
            ).fetchone()
            my_count = my["c"] if my else 0
            total = conn.execute(
                "SELECT COUNT(*) AS t FROM users WHERE COALESCE(referral_count, 0) > 0"
            ).fetchone()["t"]
            if my_count <= 0:
                return {"rank": 0, "referral_count": 0, "total_referrers": total}
            # Peringkat = jumlah user dengan count LEBIH TINGGI + 1.
            higher = conn.execute(
                "SELECT COUNT(*) AS h FROM users WHERE COALESCE(referral_count, 0) > ?",
                (my_count,)
            ).fetchone()["h"]
            return {"rank": higher + 1, "referral_count": my_count, "total_referrers": total}

    def set_referred_by(self, user_id: int, referrer_id: int) -> bool:
        """Catat siapa yang mengundang user, HANYA jika belum pernah di-set.

        Guard idempoten (cegah double-refer): UPDATE dengan WHERE referred_by IS NULL.
        Return True bila baris benar-benar ter-update (artinya referral valid & baru),
        False bila user sudah punya pengundang atau row user tidak ada.
        """
        if user_id == referrer_id:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET referred_by = ? WHERE user_id = ? AND referred_by IS NULL",
                (referrer_id, user_id)
            )
            return cur.rowcount > 0

    def credit_referral(self, referrer_id: int) -> Dict:
        """Tambah 1 referral berhasil untuk pengundang, konversi ke kuota otomatis.

        - users.referral_count += 1 (atomik).
        - Porsi kuota HASIL REFERRAL = referral_count // REFERRALS_PER_QUOTA,
          dilacak di kolom referral_earned.
        - referral_quota (ember total) DITAMBAH sebesar DELTA earned saja, jadi
          bonus admin (add_referral_quota) TIDAK ikut tertimpa. Lihat bug #9.
        Return {referral_count, referral_quota, gained_quota} — referral_quota =
        total ember (earned + bonus admin); gained_quota True bila ambang earned
        baru tercapai (dapat +delta kuota).
        """
        with self._connect() as conn:
            # Naikkan counter referral pengundang (atomik)
            conn.execute(
                "UPDATE users SET referral_count = COALESCE(referral_count, 0) + 1 WHERE user_id = ?",
                (referrer_id,)
            )
            row = conn.execute(
                "SELECT referral_count FROM users WHERE user_id = ?", (referrer_id,)
            ).fetchone()
            referral_count = (row["referral_count"] if row and row["referral_count"] is not None else 0)

            new_earned = referral_count // self.REFERRALS_PER_QUOTA

            # Pastikan row membership ada (default free); baca earned & quota lama.
            mrow = conn.execute(
                "SELECT referral_quota, referral_earned FROM memberships WHERE user_id = ?",
                (referrer_id,)
            ).fetchone()
            old_quota = (mrow["referral_quota"] if mrow and mrow["referral_quota"] is not None else 0)
            old_earned = (mrow["referral_earned"] if mrow and mrow["referral_earned"] is not None else 0)

            # Delta earned yang belum ditambahkan ke ember total. Guard >=0 supaya
            # tak pernah mengurangi bila data lama sedikit tak konsisten.
            delta = max(0, new_earned - old_earned)
            new_quota = old_quota + delta

            conn.execute("""
                INSERT INTO memberships (user_id, tier, referral_quota, referral_earned)
                VALUES (?, 'free', ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    referral_quota = excluded.referral_quota,
                    referral_earned = excluded.referral_earned
            """, (referrer_id, new_quota, new_earned))

        gained_quota = delta > 0
        return {
            "referral_count": referral_count,
            "referral_quota": new_quota,
            "gained_quota": gained_quota,
        }

    def add_referral_quota(self, user_id: int, amount: int):
        """Tambah kuota bonus (ember referral) sebesar `amount` ke user.

        Dipakai admin untuk memberi kuota bonus manual. HANYA menyentuh kolom
        referral_quota (tak mengubah tier/total_downloads/history). Membuat row
        free default bila user belum punya membership.
        """
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO memberships (user_id, tier, referral_quota)
                VALUES (?, 'free', ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    referral_quota = COALESCE(referral_quota, 0) + ?
            """, (user_id, max(0, amount), max(0, amount)))

    def set_referral_quota(self, user_id: int, amount: int):
        """Set kuota bonus (ember referral) ke nilai absolut `amount` (admin override).

        HANYA menyentuh kolom referral_quota. Membuat row free default bila belum ada.
        """
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO memberships (user_id, tier, referral_quota)
                VALUES (?, 'free', ?)
                ON CONFLICT(user_id) DO UPDATE SET referral_quota = excluded.referral_quota
            """, (user_id, max(0, amount)))

    def reset_daily_quota(self, user_id: int):
        """Reset jatah HARIAN user berbayar → kosongkan download_count & download_date.

        Setelah ini get_quota_breakdown melihat download_date != hari ini, jadi
        member_sisa balik penuh sesuai limit tier. TIDAK menyentuh total_downloads
        (statistik lifetime) maupun referral_quota (ember bonus). Untuk user free
        pemakaian ini tak berpengaruh karena kuota free dilacak via total_downloads;
        admin sebaiknya pakai add_referral_quota untuk memberi jatah ekstra ke free.
        Membuat row free default bila user belum punya membership.
        """
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO memberships (user_id, tier, download_count, download_date)
                VALUES (?, 'free', 0, '')
                ON CONFLICT(user_id) DO UPDATE SET
                    download_count = 0,
                    download_date = ''
            """, (user_id,))

    def get_bot_state(self, key: str) -> Optional[str]:
        """Ambil nilai state dari bot."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM bot_state WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else None

    def set_bot_state(self, key: str, value: str):
        """Set nilai state bot."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)",
                (key, value)
            )

    def close_all(self):
        """Tutup koneksi thread-local milik thread pemanggil (dipakai saat shutdown).

        SQLite koneksi bersifat per-thread (thread-local), jadi ini menutup koneksi
        milik thread yang memanggil (biasanya main thread saat graceful shutdown).
        WAL di-checkpoint otomatis oleh SQLite saat koneksi terakhir menutup. Aman
        dipanggil berkali-kali; error diabaikan agar tidak mengganggu proses exit.
        """
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None


# Global instance — DB file di folder data/ (anchor ke root project)
db = Database(os.path.join(DATA_DIR, "bot_data.db"))
