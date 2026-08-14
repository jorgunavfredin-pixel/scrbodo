"""
Handlers
========
Berisi:
- User command handlers (/start, /help, /queue, /membership, /upgrade)
- Message handler (link Scribd)
- Payment handlers (tier selection, payment confirmation, check, cancel)
- Queue worker (process_queue, update_queue_positions)
- Admin notification (notify_admin_cookie_expired)
- Payment callback & watcher
"""

import os
import time
import uuid
import shutil
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from telegram import Update, Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from src.core.config import (
    ADMIN_ID,
    DOWNLOAD_DIR,
    BANNER_FILE,
    MembershipTier,
    DOWNLOAD_LIMITS,
    MEMBERSHIP_PRICES,
    MEMBERSHIP_DURATION,
    TIER_NAMES,
    TIMEZONE_OFFSET,
)
from src.core.models import (
    get_wib_now,
    get_wib_datetime_str,
    UserMembership,
    membership_manager,
    bot_data,
    download_queue,
    QueueItem,
    DownloadError,
    is_scribd_link,
)
from src.workers.downloader import download_via_click, check_subscription_status
from src.utils.formatters import (
    format_membership_status,
    format_queue_status,
    format_queue_update,
    format_processing,
    format_sending,
    format_already_in_queue,
    format_quota_exceeded,
    format_error_cookie_expired,
    format_error_document_not_available,
    format_error_timeout,
    format_error_unknown,
)
from src.payments.payment import (
    payment_manager,
    create_klikqris_invoice,
    check_klikqris_status,
    start_webhook_server,
    format_price,
    get_tier_info,
    PendingPayment,
)
from src.core.database import db
from src.utils.rate_limiter import rate_limiter
from src.utils.health import health_monitor, stats_cache
# Catatan: 'src.main' TIDAK di-import di sini karena akan menimbulkan circular
# import (main.py meng-import handlers.py di puncak). Bila perlu, di-import secara
# lazy di dalam fungsi — sama seperti pola pada payment.py.

logger = logging.getLogger(__name__)


def _escape_html(text) -> str:
    """Escape karakter spesial HTML (& < >) agar aman dipakai di parse_mode='HTML'.
    Wajib untuk teks dinamis (nama file, dll) yang bisa mengandung karakter itu —
    tanpa escape, Telegram menolak kirim karena entity parse error."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ===== ANTI-SPAM COOLDOWN =====
# Jeda minimum antar-kirim link Scribd per user (detik). Menahan user yang
# spam-paste banyak link sekaligus supaya worker tidak kebanjiran.
LINK_COOLDOWN_SECONDS = 4
# {user_id: monotonic timestamp terakhir kirim link}. Pakai time.monotonic()
# supaya kebal perubahan jam sistem. In-memory (reset saat bot restart) — cukup,
# karena tujuannya cegah burst cepat, bukan kuota jangka panjang.
_last_link_ts: dict = {}


def _check_link_cooldown(user_id: int) -> float:
    """Cek cooldown link user. Return sisa detik (>0 = masih cooldown, harus
    ditolak). 0 = boleh lanjut, dan timestamp langsung diperbarui."""
    now = time.monotonic()
    last = _last_link_ts.get(user_id, 0.0)
    elapsed = now - last
    if elapsed < LINK_COOLDOWN_SECONDS:
        return LINK_COOLDOWN_SECONDS - elapsed
    _last_link_ts[user_id] = now
    return 0.0


# Global bot instance untuk notifikasi
bot_instance: Optional[Bot] = None

# ================= RETRY HELPER (network sesaat) =================

import telegram.error as _tg_err

# Error yang layak di-retry: gangguan jaringan/timeout sementara.
_RETRYABLE = (_tg_err.NetworkError, _tg_err.TimedOut)


async def _retry_telegram(action, *, retries: int = 3, base_delay: float = 1.0, what: str = "kirim Telegram"):
    """Jalankan aksi Telegram (async) dengan retry saat kena error jaringan sesaat.

    `action` adalah fungsi tanpa argumen yang MENGEMBALIKAN coroutine baru tiap
    dipanggil (mis. lambda: bot.send_message(...)), supaya tiap percobaan segar.
    - Error sementara (NetworkError/TimedOut) → tunggu (backoff) lalu coba lagi.
    - Error permanen (mis. Forbidden: user blokir bot) → langsung lempar, tak
      di-retry karena percuma.
    Return hasil aksi kalau sukses; lempar exception terakhir kalau semua gagal.
    """
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            return await action()
        except _RETRYABLE as e:
            last_exc = e
            if attempt < retries:
                delay = base_delay * attempt  # backoff linear: 1s, 2s, ...
                logger.warning(f"{what} gagal (percobaan {attempt}/{retries}): {e} — retry dalam {delay:.0f}s")
                await asyncio.sleep(delay)
            else:
                logger.error(f"{what} gagal setelah {retries} percobaan: {e}")
        except Exception as e:
            # Error non-jaringan (Forbidden, BadRequest, dll) — jangan retry.
            raise
    if last_exc:
        raise last_exc


# ================= NOTIFIKASI ADMIN =================

async def notify_admin_cookie_expired(username: str):
    """Kirim notifikasi ke admin bahwa cookie expired"""
    global bot_instance
    
    if not bot_instance:
        return
    
    now = get_wib_now()
    
    if bot_data.last_admin_notif:
        try:
            last_notif = datetime.strptime(bot_data.last_admin_notif, "%Y-%m-%d %H:%M:%S")
            wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
            last_notif = last_notif.replace(tzinfo=wib)
            if now - last_notif < timedelta(hours=1):
                logger.info("⏭️ Skip notif admin (cooldown)")
                return
        except Exception:
            pass
    
    if bot_data.cookie_expired and bot_data.last_admin_notif:
        logger.info("⏭️ Skip notif admin (sudah notif sebelumnya)")
        return
    
    bot_data.cookie_expired = True
    bot_data.cookie_expired_at = get_wib_datetime_str()
    bot_data.last_admin_notif = get_wib_datetime_str()
    bot_data.save()
    
    message = (
        f"🚨 <b>ALERT: Cookie Expired!</b>\n\n"
        f"Bot mendeteksi cookie sudah tidak valid.\n"
        f"⏰ Terdeteksi pada: {now.strftime('%d %b %Y, %H:%M WIB')}\n\n"
        f"❌ Request gagal dari: @{username}\n\n"
        f"⚠️ Semua request akan gagal sampai cookie diperbarui.\n\n"
        f"🔧 <b>Cara perbarui:</b>\n"
        f"1. Login ke Scribd di browser\n"
        f"2. Ambil cookie <code>_scribd_session</code>\n"
        f"3. Buka /panel lalu Set Cookie"
    )
    
    try:
        await bot_instance.send_message(
            chat_id=ADMIN_ID,
            text=message,
            parse_mode='HTML'
        )
        logger.info("✅ Notifikasi cookie expired terkirim ke admin")
    except Exception as e:
        logger.error(f"❌ Gagal kirim notifikasi ke admin: {e}")


async def notify_admin_new_user(user_id: int, username: str, first_name: str):
    """Kirim notifikasi ke admin bahwa ada user baru"""
    global bot_instance
    if not bot_instance:
        return
    
    total_users = bot_data.get_user_count()
    now = get_wib_now()
    
    message = (
        f"👤 <b>User Baru!</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"📛 Nama: {first_name}\n"
        f"🔗 Username: @{username}\n"
        f"⏰ Waktu: {now.strftime('%d %b %Y, %H:%M WIB')}\n\n"
        f"👨‍👩‍👧‍👦 Total user sekarang: {total_users}"
    )
    
    try:
        await bot_instance.send_message(
            chat_id=ADMIN_ID,
            text=message,
            parse_mode='HTML'
        )
    except Exception as e:
        logger.error(f"Gagal kirim notif user baru: {e}")


async def notify_admin_download_log(user_id: int, username: str, url: str, success: bool, file_name: str = None, file_size: float = 0, error_type: str = None):
    """Kirim log download ke admin (berhasil/gagal)"""
    global bot_instance
    if not bot_instance:
        return
    
    now = get_wib_now()
    
    if success:
        message = (
            f"✅ <b>Download Berhasil</b>\n\n"
            f"👤 User: @{username} (<code>{user_id}</code>)\n"
            f"🔗 URL: {url}\n"
            f"📄 File: {file_name}\n"
            f"📦 Ukuran: {file_size:.2f} MB\n"
            f"⏰ Waktu: {now.strftime('%H:%M:%S WIB')}"
        )
    else:
        error_details = {
            DownloadError.COOKIE_EXPIRED: (
                "🔐 Cookie Expired",
                "Session login Scribd sudah tidak valid. Perlu update cookie baru via /panel → Set Cookie."
            ),
            DownloadError.DOCUMENT_NOT_AVAILABLE: (
                "📄 Dokumen Tidak Tersedia",
                "Tombol download tidak ditemukan. Dokumen mungkin dihapus, dibatasi aksesnya, atau link tidak valid."
            ),
            DownloadError.TIMEOUT: (
                "⏱️ Timeout",
                "Download melebihi batas waktu 120 detik. Server Scribd lambat atau file terlalu besar."
            ),
            DownloadError.UNKNOWN: (
                "❓ Unknown Error",
                "Error tidak dikenal pada Selenium/Chrome. Bisa karena crash browser atau perubahan UI Scribd."
            ),
            "file_too_large": (
                "📦 File Terlalu Besar",
                "File berhasil didownload tapi melebihi batas 50 MB Telegram. Tidak bisa dikirim."
            ),
        }
        error_label, error_desc = error_details.get(error_type, ("❓ Unknown", "Error tidak diketahui"))
        
        message = (
            f"❌ <b>Download Gagal</b>\n\n"
            f"👤 User: @{username} (<code>{user_id}</code>)\n"
            f"🔗 URL: {url}\n"
            f"⚠️ Error: {error_label}\n"
            f"📝 Detail: {error_desc}\n"
            f"⏰ Waktu: {now.strftime('%H:%M:%S WIB')}"
        )
    
    try:
        await bot_instance.send_message(
            chat_id=ADMIN_ID,
            text=message,
            parse_mode='HTML'
        )
    except Exception as e:
        logger.error(f"Gagal kirim log download: {e}")


async def notify_admin_membership_purchase(user_id: int, username: str, tier: str, amount: int):
    """Kirim notifikasi ke admin bahwa ada pembelian membership"""
    global bot_instance
    if not bot_instance:
        return
    
    now = get_wib_now()
    tier_info = get_tier_info(tier)
    
    message = (
        f"💰 <b>Membership Terjual!</b>\n\n"
        f"👤 User: @{username} (<code>{user_id}</code>)\n"
        f"🏷️ Paket: {tier_info['emoji']} {tier_info['name']}\n"
        f"💵 Pembayaran: {format_price(amount)}\n"
        f"⏰ Waktu: {now.strftime('%d %b %Y, %H:%M WIB')}"
    )
    
    try:
        await bot_instance.send_message(
            chat_id=ADMIN_ID,
            text=message,
            parse_mode='HTML'
        )
    except Exception as e:
        logger.error(f"Gagal kirim notif membership: {e}")

# ================= WORKER ANTRIAN =================

async def update_queue_positions():
    items = await download_queue.get_all_items()
    total = len(items)
    
    for i, item in enumerate(items):
        position = i + 1
        if position > 1:
            try:
                lang = bot_data.get_user_lang(item.user_id)
                await item.status_message.edit_text(
                    t("queue_update", lang, position=position, total=total, est_min=position, est_max=position+1),
                    parse_mode='HTML'
                )
            except Exception:
                pass

async def worker_loop(worker):
    """Loop konsumen antrian untuk SATU worker Selenium.

    Dijalankan satu instance per worker (sebanyak WORKER_COUNT) oleh main.py,
    sehingga N request bisa diproses PARALEL — tiap worker mengambil item dari
    antrian yang sama secara mandiri. remove_first() dikunci lock agar dua worker
    tak mengambil item yang sama. Tidak ada lagi gembok is_processing global.
    """
    while True:
        item = await download_queue.remove_first()
        if not item:
            await asyncio.sleep(1)
            continue

        try:
            logger.info(f"📥 [W{worker.worker_id}] Memproses request dari user {item.user_id}: {item.url}")

            # Update stats
            stats_cache.invalidate('dashboard')

            # Update status: giliran tiba
            try:
                lang = db.get_user_language(item.user_id)
                await item.status_message.edit_text(t("queue_your_turn", lang), parse_mode='HTML')
            except Exception:
                pass

            # Update posisi antrian user lain
            await update_queue_positions()

            # Download pakai worker milik loop ini (browser standby + cookie).
            # Jika mati, worker.download() otomatis restart sendiri.
            file_path, error_type = await asyncio.to_thread(
                worker.download, item.url, item.download_dir
            )
            logger.info(f"🏁 [W{worker.worker_id}] Hasil: {error_type}")

            # Catat download selesai untuk rate limiter
            rate_limiter.record_download(item.user_id)

            # Catatan: alert cookie expired ke admin ditangani SEKALI saja lewat
            # notify_admin_cookie_expired() di blok kegagalan bawah (versi lengkap
            # dgn username + cooldown 1 jam). health_monitor.check_cookie_expired
            # sengaja TIDAK dipanggil lagi agar admin tak dapat notif dobel.

            if error_type == DownloadError.SUCCESS and file_path and os.path.exists(file_path):
                try:
                    lang = db.get_user_language(item.user_id)
                    await item.status_message.edit_text(t("sending_file", lang), parse_mode='HTML')

                    file_size = os.path.getsize(file_path) / (1024 * 1024)

                    if file_size > 50:
                        lang = db.get_user_language(item.user_id)
                        await item.status_message.edit_text(
                            t("file_too_large", lang, filename=os.path.basename(file_path), size=f"{file_size:.2f}"),
                            parse_mode='HTML'
                        )

                        # Cleanup
                        os.remove(file_path)
                        db.update_stats(failed=1)
                        # File tak jadi terkirim → kembalikan kuota yang di-reserve.
                        db.refund_download(item.user_id, item.quota_bucket)
                    else:
                        lang = db.get_user_language(item.user_id)
                        # Kuota sudah dipotong saat ENQUEUE (reserve). Jadi sisa untuk
                        # caption adalah nilai sekarang APA ADANYA (tanpa -1) — potongan
                        # untuk download ini sudah tercermin di angka ini.
                        remaining = db.get_remaining_downloads(item.user_id)

                        # Baca file ke memori supaya tiap percobaan retry mengirim
                        # data segar (stream file akan habis setelah 1 kirim).
                        with open(file_path, 'rb') as f:
                            file_bytes = f.read()
                        _fname = os.path.basename(file_path)
                        _caption = t("dl_success", lang, filename=_fname, remaining=remaining)

                        await _retry_telegram(
                            lambda: item.status_message.reply_document(
                                document=file_bytes,
                                filename=_fname,
                                caption=_caption,
                                parse_mode='HTML',
                            ),
                            what=f"upload file ke user {item.user_id}",
                        )

                        # ===== FILE BERHASIL TERKIRIM KE MEMBER =====
                        # Kuota SUDAH dipotong saat enqueue (reserve), jadi TIDAK
                        # dipotong lagi di sini. Karena upload sukses, reserve itu
                        # dibiarkan (tidak di-refund) — inilah konsumsi final.
                        # update_stats(success=1) menaikkan daily_success; ditaruh
                        # sebelum operasi non-kritis agar status "berhasil" tak bisa
                        # dibatalkan oleh error delete/cleanup di bawah.
                        db.update_stats(success=1)

                        # Operasi non-kritis: kegagalan di sini TIDAK boleh mengubah
                        # hasil jadi "failed" (file sudah terkirim & tercatat sukses).
                        try:
                            await item.status_message.delete()
                        except Exception:
                            pass
                        try:
                            os.remove(file_path)
                        except Exception:
                            pass
                        try:
                            db.add_to_history(item.user_id, _fname, item.url)
                        except Exception:
                            pass
                        try:
                            await notify_admin_download_log(
                                user_id=item.user_id,
                                username=item.username,
                                url=item.url,
                                success=True,
                                file_name=_fname,
                                file_size=file_size,
                            )
                        except Exception:
                            pass

                except Exception as e:
                    # Gagal KIRIM ke member (upload gagal / retry habis). File mungkin
                    # berhasil ter-download dari Scribd, tapi TIDAK sampai ke member →
                    # sesuai aturan: TIDAK dihitung berhasil, dicatat sebagai failed.
                    logger.error(f"Error upload: {e}")
                    try:
                        lang = db.get_user_language(item.user_id)
                        await item.status_message.edit_text(t("err_unknown", lang), parse_mode='HTML')
                    except Exception:
                        pass
                    db.update_stats(failed=1)
                    # Upload gagal → file tak sampai ke member → kembalikan kuota.
                    db.refund_download(item.user_id, item.quota_bucket)
            else:
                # State DB (stats + refund kuota) DIDAHULUKAN sebelum operasi Telegram.
                # Kalau edit_text/notify_admin melempar (mis. pesan sudah dihapus →
                # BadRequest), pencatatan gagal & pengembalian kuota tetap jalan (B4).
                db.update_stats(failed=1)
                db.refund_download(item.user_id, item.quota_bucket)

                lang = bot_data.get_user_lang(item.user_id)
                try:
                    if error_type == DownloadError.COOKIE_EXPIRED:
                        await item.status_message.edit_text(t("err_cookie_expired", lang), parse_mode='HTML')
                        await notify_admin_cookie_expired(item.username)
                    elif error_type == DownloadError.DOCUMENT_NOT_AVAILABLE:
                        await item.status_message.edit_text(t("err_doc_not_available", lang), parse_mode='HTML')
                    elif error_type == DownloadError.TIMEOUT:
                        await item.status_message.edit_text(t("err_timeout", lang), parse_mode='HTML')
                    else:
                        await item.status_message.edit_text(t("err_unknown", lang), parse_mode='HTML')
                except Exception as e:
                    logger.warning(f"Gagal update pesan status gagal-download: {e}")

                # Notif admin: download gagal (jangan sampai menggagalkan alur)
                try:
                    await notify_admin_download_log(
                        user_id=item.user_id,
                        username=item.username,
                        url=item.url,
                        success=False,
                        error_type=error_type
                    )
                except Exception as e:
                    logger.warning(f"Gagal notif admin download-log: {e}")

            # Cleanup temp-dir. Kalau gagal, folder menumpuk & disk bisa penuh
            # diam-diam — jadi di-log (warning), bukan ditelan.
            try:
                if os.path.exists(item.download_dir):
                    shutil.rmtree(item.download_dir)
            except Exception as e:
                logger.warning(f"Gagal cleanup {item.download_dir}: {e}")

        except asyncio.CancelledError:
            # Worker di-cancel (mis. shutdown) SAAT item sedang diproses. Item
            # sudah keluar dari antrian via remove_first → tanpa penanganan ini
            # request user HILANG tanpa jejak (bug #11). Kembalikan ke DEPAN
            # antrian supaya bisa diproses lagi (oleh worker lain / setelah
            # restart reload). JANGAN refund kuota: request tidak gagal, hanya
            # ditunda — refund + retry akan menggandakan potongan.
            try:
                download_queue.add_front(item)
                logger.warning(f"[W{worker.worker_id}] Cancelled saat proses user {item.user_id}; item dikembalikan ke antrian")
            except Exception:
                logger.error(f"[W{worker.worker_id}] Gagal mengembalikan item user {item.user_id} ke antrian saat cancel")
            raise  # propagate: hormati pembatalan/shutdown
        except Exception as e:
            import traceback
            logger.error(f"Error worker_loop [W{worker.worker_id}]: {e}\n{traceback.format_exc()}")
            # Crash tak terduga saat memproses (mis. worker.download melempar):
            # kuota sudah di-reserve saat enqueue tapi file tak sampai ke member.
            # Refund di sini aman dari double-refund — jalur kegagalan di dalam
            # blok try sudah menangani kasusnya sendiri & tidak melempar ke sini.
            try:
                db.refund_download(item.user_id, item.quota_bucket)
            except Exception:
                logger.error(f"Gagal refund kuota untuk user {item.user_id} setelah crash worker")
        finally:
            # Jeda kecil antar item supaya loop tak spin terlalu ketat.
            await asyncio.sleep(0.5)

# ================= DASHBOARD HELPERS =================

from src.utils.lang import t

def _get_dashboard_keyboard(lang: str = "id"):
    """Keyboard utama dashboard /start"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_help", lang), callback_data="dash_help"),
            InlineKeyboardButton(t("btn_upgrade", lang), callback_data="dash_upgrade"),
        ],
        [
            InlineKeyboardButton(t("btn_history", lang), callback_data="dash_activity"),
            InlineKeyboardButton(t("btn_shop", lang), callback_data="dash_shop"),
        ],
        [
            InlineKeyboardButton(t("btn_referral", lang), callback_data="dash_referral"),
        ],
        [
            InlineKeyboardButton(t("btn_lang", lang), callback_data="dash_lang"),
            InlineKeyboardButton(t("btn_support", lang), callback_data="dash_support"),
        ],
    ])

def _get_back_keyboard(lang: str = "id"):
    """Keyboard kembali ke dashboard"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("btn_back", lang), callback_data="dash_home")]
    ])

def _build_dashboard_caption(user_id: int, first_name: str) -> str:
    """Build caption utama dashboard"""
    lang = bot_data.get_user_lang(user_id)
    member = membership_manager.get_member(user_id)
    tier = member.get_effective_tier()
    # Pisah tampilan: Limit = kuota MEMBER (sesuai tier), bonus referral baris sendiri.
    _q = db.get_quota_breakdown(user_id)
    member_sisa = _q["member_sisa"]
    referral_sisa = _q["referral_sisa"]

    tier_labels = {
        MembershipTier.FREE: "⭐ Free",
        MembershipTier.DAILY: "⚡ Daily",
        MembershipTier.MONTHLY: "👑 Monthly",
    }
    tier_label = tier_labels.get(tier, "⭐ Free")
    remaining_text = str(member_sisa)
    
    # Get username
    user_info = bot_data.registered_users.get(str(user_id), {})
    username = user_info.get("username", "-")
    
    total_users = bot_data.get_user_count()
    # SATU sumber, konsisten all-time (get_download_stats):
    #   - dokumen berhasil = alltime.success = "lifetime" = SUM total_downloads
    #     semua member (real). Sesuai aturan count baru, hanya file yang benar
    #     terkirim ke member yang menaikkannya.
    #   - success rate = ALL-TIME = lifetime / (lifetime + failed_alltime), sepasang
    #     dengan angka "dokumen berhasil" di atasnya (bukan lagi angka harian).
    _dl_stats = db.get_download_stats()
    total_downloads = _dl_stats["alltime"]["success"]   # dokumen berhasil (SUM, all-time)
    # Member aktif berbayar = tier != free & belum expired (dari get_stats).
    active_members = db.get_stats()["active_members"]

    # Sisa hari membership (buat tier berbayar) — dibulatkan ke ATAS biar tidak
    # menyesatkan (mis. 11,3 hari → "12 hari"). None kalau free / tak ada expiry.
    days_left = None
    if tier != MembershipTier.FREE and member.expires_at:
        try:
            exp = datetime.strptime(member.expires_at, "%Y-%m-%d %H:%M:%S")
            wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
            exp = exp.replace(tzinfo=wib)
            secs = (exp - get_wib_now()).total_seconds()
            if secs > 0:
                import math as _math
                days_left = max(1, _math.ceil(secs / 86400))
        except Exception:
            days_left = None

    # Teaser referral: berapa lagi ajakan menuju +1 kuota berikutnya (buat dorong
    # user ngajak teman). Hanya ditampilkan kalau memang masih kurang (progress>0).
    _ref = db.get_referral_stats(user_id)
    _per = db.REFERRALS_PER_QUOTA
    _ref_progress = _ref["referral_count"] % _per
    ref_need = (_per - _ref_progress) if _ref_progress > 0 else _per

    now = get_wib_now()
    date_str = now.strftime("%d %b %Y, %H:%M WIB")
    
    # Build caption
    caption = t("dash_hello", lang, name=first_name) + "\n"
    caption += f"<i>{date_str}</i>\n\n"
    
    # User Info
    caption += t("dash_userinfo", lang) + "\n"
    caption += t("dash_uid", lang, uid=user_id) + "\n"
    caption += t("dash_username", lang, username=username) + "\n"
    caption += t("dash_tier", lang, tier=tier_label) + "\n"
    caption += t("dash_limit", lang, remaining=remaining_text) + "\n"
    # Baris bonus referral hanya muncul kalau memang masih ada sisa (>=1)
    if referral_sisa >= 1:
        caption += t("dash_ref_bonus", lang, sisa=referral_sisa) + "\n"
    if tier != MembershipTier.FREE and member.expires_at:
        # Exp + sisa hari (mis. "2026-09-10 14:30 (sisa 12 hari)") biar user langsung
        # ngeh mendekati habis → dorong perpanjang.
        if days_left is not None:
            caption += t("dash_exp", lang, exp=member.expires_at, days=days_left) + "\n"
        else:
            caption += f"└  <b>Exp</b>: 📅 {member.expires_at}\n"
    caption += t("dash_total_dl", lang, count=member.total_downloads) + "\n"
    # Teaser referral: ajak {ref_need} teman lagi = +1 kuota.
    caption += t("dash_ref_teaser", lang, need=ref_need) + "\n"

    # Bot Statistics
    caption += "\n" + t("dash_stats", lang) + "\n"
    caption += t("dash_users", lang, count=f"{total_users:,}") + "\n"
    caption += t("dash_docs", lang, count=f"{total_downloads:,}") + "\n"
    caption += t("dash_sold", lang, count=active_members) + "\n"
    
    caption += "\n" + t("dash_shortcuts", lang) + "\n"
    caption += "/start \u2014 Dashboard\n\n"
    caption += t("dash_cta", lang)
    
    return caption

# Cache banner file_id agar tidak upload ulang
_banner_file_id = None


def _parse_referrer_id(args) -> Optional[int]:
    """Ambil referrer_id dari payload deep-link `/start`.

    Telegram mengirim payload sebagai context.args[0]. Format yang diterima:
    'ref_<id>' (dipakai link kita) atau '<id>' polos. Return int user_id
    pengundang, atau None bila tidak ada / tidak valid.
    """
    if not args:
        return None
    payload = str(args[0]).strip()
    if payload.startswith("ref_"):
        payload = payload[4:]
    try:
        return int(payload)
    except (TypeError, ValueError):
        return None


async def _process_referral(new_user_id: int, referrer_id: int):
    """Proses satu referral saat user BARU join lewat deep-link.

    Guard berlapis (semua di-cek sebelum kredit):
      - tidak boleh refer diri sendiri (new_user_id == referrer_id)
      - referrer harus user terdaftar yang valid
      - user baru belum punya pengundang (set_referred_by idempoten, return False
        bila sudah pernah di-set → cegah double-count)
    Bila valid: kredit referral ke pengundang + kirim notifikasi (2 macam).
    """
    if referrer_id == new_user_id:
        return
    if db.get_user(referrer_id) is None:
        return  # referrer tidak dikenal → abaikan

    # Catat pengundang (hanya berhasil sekali per user)
    if not db.set_referred_by(new_user_id, referrer_id):
        return  # user sudah punya pengundang → tidak double-count

    result = db.credit_referral(referrer_id)
    count = result["referral_count"]
    quota = result["referral_quota"]
    per = db.REFERRALS_PER_QUOTA
    # Progress menuju kelipatan berikutnya (tampil 'per/per' saat pas kelipatan)
    progress = count % per
    if progress == 0:
        progress = per

    r_lang = bot_data.get_user_lang(referrer_id)
    msg = t("ref_notif_joined", r_lang, progress=progress, per=per)
    if result["gained_quota"]:
        msg += "\n" + t("ref_notif_reward", r_lang, quota=quota)

    if bot_instance:
        try:
            await _retry_telegram(
                lambda: bot_instance.send_message(
                    chat_id=referrer_id, text=msg, parse_mode='HTML'
                ),
                what=f"notif referral ke {referrer_id}",
            )
        except Exception as e:
            # Pengundang mungkin blokir bot / chat tak tersedia — kredit tetap
            # tersimpan di DB, cukup log.
            logger.info(f"Gagal kirim notif referral ke {referrer_id}: {e}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global _banner_file_id
    user_id = update.effective_user.id
    username = update.effective_user.username or str(user_id)
    first_name = update.effective_user.first_name or "kak"

    # Ban check
    if db.is_banned(user_id):
        lang = bot_data.get_user_lang(user_id)
        await update.message.reply_text(t("banned_notice", lang), parse_mode='HTML')
        return

    is_new = bot_data.add_user(user_id, username)

    if is_new:
        await notify_admin_new_user(user_id, username, first_name)

        # Referral: proses HANYA untuk user yang benar-benar baru (anti-abuse),
        # bila datang lewat deep-link `?start=ref_<id>`.
        referrer_id = _parse_referrer_id(context.args)
        if referrer_id is not None:
            try:
                await _process_referral(user_id, referrer_id)
            except Exception as e:
                logger.error(f"Error proses referral {user_id} <- {referrer_id}: {e}")
    
    lang = bot_data.get_user_lang(user_id)
    caption = _build_dashboard_caption(user_id, first_name)
    keyboard = _get_dashboard_keyboard(lang)
    
    try:
        if _banner_file_id:
            await update.message.reply_photo(
                photo=_banner_file_id,
                caption=caption,
                parse_mode='HTML',
                reply_markup=keyboard
            )
        elif BANNER_FILE:
            with open(BANNER_FILE, 'rb') as photo:
                msg = await update.message.reply_photo(
                    photo=photo,
                    caption=caption,
                    parse_mode='HTML',
                    reply_markup=keyboard
                )
                if msg.photo:
                    _banner_file_id = msg.photo[-1].file_id
                    logger.info(f"📸 Banner cached: {_banner_file_id[:20]}...")
        else:
            await update.message.reply_text(caption, parse_mode='HTML', reply_markup=keyboard)
    except Exception as e:
        err_str = str(e).lower()
        # User blocked bot / deactivated → skip, jangan retry
        if "blocked" in err_str or "forbidden" in err_str or "deactivated" in err_str:
            logger.info(f"⏭️ User {user_id} blocked bot, skip banner")
            return
        # Error lain → fallback text-only
        logger.warning(f"⚠️ Banner failed: {e}")
        try:
            await update.message.reply_text(caption, parse_mode='HTML', reply_markup=keyboard)
        except Exception:
            pass






async def handle_tier_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle callback dari pilihan tier"""
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    lang = bot_data.get_user_lang(user_id)
    data = query.data
    
    if data == "tier_cancel":
        msg = t("pay_cancelled_short", lang)
        try:
            await query.edit_message_caption(caption=msg, parse_mode='HTML')
        except Exception:
            await query.edit_message_text(msg, parse_mode='HTML')
        return
    
    if data.startswith("tier_"):
        tier = data.replace("tier_", "")
        
        if tier not in [MembershipTier.DAILY, MembershipTier.MONTHLY]:
            msg = t("pay_invalid_tier", lang)
            try:
                await query.edit_message_caption(caption=msg, parse_mode='HTML')
            except Exception:
                await query.edit_message_text(msg, parse_mode='HTML')
            return
        
        # Tampilkan konfirmasi pembayaran
        tier_info = get_tier_info(tier)
        
        keyboard = [
            [InlineKeyboardButton(t("pay_btn_pay", lang), callback_data=f"pay_{tier}")],
            [InlineKeyboardButton(t("btn_back", lang), callback_data="dash_upgrade")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        msg = t("pay_confirm_title", lang) + "\n\n"
        msg += t("pay_confirm_body", lang,
                 emoji=tier_info['emoji'], name=tier_info['name'],
                 price=format_price(MEMBERSHIP_PRICES.get(tier, 0)),
                 duration=MEMBERSHIP_DURATION.get(tier, 1), limit=tier_info['limit'])
        
        try:
            await query.edit_message_caption(caption=msg, parse_mode='HTML', reply_markup=reply_markup)
        except Exception:
            await query.edit_message_text(msg, parse_mode='HTML', reply_markup=reply_markup)

async def handle_payment_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle callback konfirmasi pembayaran"""
    query = update.callback_query
    
    user_id = query.from_user.id
    lang = bot_data.get_user_lang(user_id)
    username = query.from_user.username or str(user_id)
    first_name = query.from_user.first_name or "kak"
    chat_id = query.message.chat_id
    data = query.data
    
    if data == "pay_cancel":
        msg = t("pay_cancelled", lang)
        try:
            await query.edit_message_caption(caption=msg, parse_mode='HTML')
        except Exception:
            await query.edit_message_text(msg, parse_mode='HTML')
        return
    
    if data.startswith("pay_"):
        tier = data.replace("pay_", "")
        
        if tier not in [MembershipTier.DAILY, MembershipTier.MONTHLY]:
            msg = t("pay_invalid_tier", lang)
            try:
                await query.edit_message_caption(caption=msg, parse_mode='HTML')
            except Exception:
                await query.edit_message_text(msg, parse_mode='HTML')
            return
        
        # Show loading notification
        await query.answer(t("pay_loading", lang), show_alert=False)

        # Hapus message lama
        try:
            await query.message.delete()
        except Exception:
            pass

        # Buat invoice di KlikQRIS (create + simpan DB + return qris_url)
        result = await payment_manager.create_payment(
            user_id=user_id,
            tier=tier,
            chat_id=chat_id,
            message_id=0,  # diisi setelah foto QRIS terkirim
        )

        if not result["success"]:
            error_msg = t("pay_error", lang, error=result.get('error', 'Unknown error'))
            await context.bot.send_message(chat_id=chat_id, text=error_msg, parse_mode='HTML')
            return

        # KlikQRIS memberi gambar QR langsung (qris_url) — pakai apa adanya
        qr_url = result["qris_url"]

        # Tampilkan QRIS sebagai message baru
        tier_info = get_tier_info(tier)

        keyboard = [
            [InlineKeyboardButton(t("pay_btn_check", lang), callback_data=f"check_{result['invoice_id']}")],
            [InlineKeyboardButton(t("pay_btn_cancel", lang), callback_data=f"cancel_{result['invoice_id']}")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        # Format total pembayaran (termasuk fee)
        total_formatted = format_price(result["total_payment"])
        fee_formatted = format_price(result.get("fee", 0))

        caption = t("pay_invoice_title", lang) + "\n\n"
        caption += t("pay_invoice_body", lang,
                 emoji=tier_info['emoji'], name=tier_info['name'],
                 price=format_price(result['amount']), fee=fee_formatted,
                 total=total_formatted, invoice_id=result['invoice_id'],
                 expires=result['expires_at'])

        # Kirim QR code sebagai FOTO
        invoice_msg = await context.bot.send_photo(
            chat_id=chat_id,
            photo=qr_url,
            caption=caption,
            parse_mode='HTML',
            reply_markup=reply_markup
        )

        # Update message_id pada payment yang sudah tersimpan
        pending = payment_manager.get_payment(result["invoice_id"])
        if pending:
            pending.message_id = invoice_msg.message_id
            payment_manager.save()

async def handle_payment_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle callback cek status pembayaran"""
    query = update.callback_query
    user_id = query.from_user.id
    lang = bot_data.get_user_lang(user_id)
    
    data = query.data
    
    if data.startswith("check_"):
        invoice_id = data.replace("check_", "")
        
        payment = payment_manager.get_payment(invoice_id)
        if not payment:
            await query.answer(t("pay_invoice_not_found", lang), show_alert=True)
            # Hapus message QRIS yang sudah tidak valid
            try: await query.message.delete()
            except Exception: pass
            return

        if payment.status != "pending":
            await query.answer(t("pay_already_processed", lang), show_alert=True)
            # Hapus message QRIS yang sudah selesai/expired
            try: await query.message.delete()
            except Exception: pass
            return
        
        await query.answer(t("pay_checking", lang))

        # Cek status di KlikQRIS (status ter-normalisasi: completed/expired/pending)
        result = await check_klikqris_status(invoice_id)

        if result.get("success") and result.get("status") == "completed":
            # Guard idempoten sebelum aktivasi
            current = payment_manager.get_payment(invoice_id)
            if current and current.status == "pending":
                payment_manager.complete_payment(invoice_id)
                try:
                    await on_payment_completed(current)
                except MembershipActivationError as e:
                    # Aktivasi gagal → revert ke pending; poller akan retry.
                    payment_manager.revert_to_pending(invoice_id)
                    logger.error(f"Aktivasi via cek manual gagal, revert ke pending: {invoice_id}: {e}")
            return
        else:
            await query.answer(t("pay_not_received", lang), show_alert=True)

async def handle_payment_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle callback batalkan pembayaran"""
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    lang = bot_data.get_user_lang(user_id)
    data = query.data
    
    if data.startswith("cancel_"):
        invoice_id = data.replace("cancel_", "")
        
        payment = payment_manager.get_payment(invoice_id)
        
        if payment and payment.status == "pending":
            # Cancel di local (KlikQRIS tidak perlu cancel API call)
            payment_manager.cancel_payment(invoice_id)
            
            msg = t("pay_cancelled", lang)
            try:
                await query.message.delete()
            except Exception:
                pass
            await context.bot.send_message(chat_id=query.message.chat_id, text=msg, parse_mode='HTML')
        else:
            msg = t("pay_not_found", lang)
            await query.answer(msg, show_alert=True)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()
    user_id = update.effective_user.id
    username = update.effective_user.username or str(user_id)
    chat_id = update.effective_chat.id

    # Ban check
    if db.is_banned(user_id):
        lang = bot_data.get_user_lang(user_id)
        await update.message.reply_text(t("banned_notice", lang), parse_mode='HTML')
        return
    
    bot_data.add_user(user_id, username)
    
    lang = bot_data.get_user_lang(user_id)
    
    if not is_scribd_link(url):
        await update.message.reply_text(t("invalid_link", lang), parse_mode='HTML')
        return

    # Anti-spam: tolak kalau kirim link terlalu cepat beruntun (< cooldown).
    _wait = _check_link_cooldown(user_id)
    if _wait > 0:
        await update.message.reply_text(
            t("cooldown_wait", lang, seconds=int(_wait) + 1), parse_mode='HTML')
        return

    member = membership_manager.get_member(user_id)

    # Guard "sudah ada request di antrian" DULU (murah) supaya link duplikat tidak
    # ikut mereserve kuota. Ini juga lapis pertama anti-spam.
    if download_queue.user_has_pending_request(user_id):
        position = download_queue.get_user_position(user_id)
        await update.message.reply_text(t("already_in_queue", lang, position=position), parse_mode='HTML')
        return

    # RESERVE kuota SECARA ATOMIK di sini (bukan setelah upload). Ini menutup
    # celah TOCTOU: dulu kuota dicek saat enqueue tapi baru dipotong setelah
    # upload, sehingga link kedua yang dikirim saat link pertama masih diproses
    # worker (sudah keluar dari antrian) bisa lolos. record_download memotong
    # satu ember (member/referral) dalam satu transaksi SQLite.
    # Kalau download gagal, worker akan refund_download(bucket) otomatis.
    reservation = db.record_download(user_id)
    if not reservation.get("consumed"):
        limit = DOWNLOAD_LIMITS.get(member.get_effective_tier(), 0)
        await update.message.reply_text(t("quota_exceeded", lang, limit=limit), parse_mode='HTML')
        return
    quota_bucket = reservation.get("bucket")

    request_id = str(uuid.uuid4())[:8]
    unique_download_dir = os.path.join(DOWNLOAD_DIR, f"user_{user_id}_{request_id}")
    
    # Jumlah item yang sudah antri SEBELUM request ini masuk. Kalau masih di
    # bawah jumlah worker, berarti ada worker nganggur yang langsung mengambil
    # request ini → tampilkan "sedang diproses". Kalau semua worker sibuk →
    # request ini mengantri di posisi total_after_add.
    from src.core.config import WORKER_COUNT
    already_queued = download_queue.get_total()
    total_after_add = already_queued + 1

    if already_queued < WORKER_COUNT:
        status_msg = await update.message.reply_text(
            t("processing_download", lang), parse_mode='HTML'
        )
    else:
        status_msg = await update.message.reply_text(
            t("queue_entered", lang, position=total_after_add, total=total_after_add, est_min=total_after_add, est_max=total_after_add+1),
            parse_mode='HTML'
        )
    
    queue_item = QueueItem(
        request_id=request_id,
        user_id=user_id,
        username=username,
        chat_id=chat_id,
        url=url,
        status_message=status_msg,
        download_dir=unique_download_dir,
        quota_bucket=quota_bucket,
    )

    download_queue.add(queue_item)


# ================= PAYMENT CALLBACK =================

class MembershipActivationError(Exception):
    """Aktivasi membership gagal SETELAH payment ditandai completed.

    Dipakai on_payment_completed untuk memberi sinyal ke pemanggil bahwa status
    payment perlu di-revert ke 'pending' (retry oleh poller). Error cosmetic
    lain (notif/hapus pesan) TIDAK memakai tipe ini → tidak memicu revert.
    """
    pass


async def on_payment_completed(payment: PendingPayment):
    """Callback ketika pembayaran selesai.

    Raise MembershipActivationError jika aktivasi membership gagal — pemanggil
    HARUS menangkapnya dan me-revert status payment ke 'pending'.
    """
    global bot_instance

    if not bot_instance:
        logger.error("Bot instance not available for payment callback")
        return
    
    try:
        # Check if this is a shop order
        if payment.tier == "shop":
            from src.shop.shop import deliver_shop_order
            # Delete QRIS message
            try:
                await bot_instance.delete_message(chat_id=payment.chat_id, message_id=payment.message_id)
            except Exception:
                pass
            await deliver_shop_order(payment.invoice_id, bot_instance)
            logger.info(f"Shop order delivered: {payment.invoice_id}")
            return

        # ===== AKTIVASI MEMBERSHIP (operasi KRITIS) =====
        # Kalau upgrade_member melempar (mis. 'database is locked'), user sudah
        # bayar tapi belum dapat membership. JANGAN telan error: alert admin lalu
        # re-raise supaya pemanggil mengembalikan status payment ke 'pending'
        # (revert) agar poller mencoba lagi. Hanya blok ini yang boleh me-revert;
        # langkah cosmetic di bawah (notif/hapus pesan) tak boleh memicu retry
        # karena upgrade_member memperpanjang dari expiry lama → retry = dobel durasi.
        try:
            member = membership_manager.upgrade_member(payment.user_id, payment.tier)
        except Exception as e:
            logger.error(f"GAGAL aktivasi membership user {payment.user_id} "
                         f"(invoice {payment.invoice_id}, tier {payment.tier}): {e}")
            try:
                await bot_instance.send_message(
                    chat_id=ADMIN_ID,
                    text=(f"🚨 <b>AKTIVASI MEMBERSHIP GAGAL</b>\n\n"
                          f"User: <code>{payment.user_id}</code>\n"
                          f"Invoice: <code>{payment.invoice_id}</code>\n"
                          f"Tier: <b>{payment.tier}</b>\n"
                          f"Error: <code>{e}</code>\n\n"
                          f"Status payment dikembalikan ke <b>pending</b>; poller akan "
                          f"mencoba aktivasi ulang otomatis. Cek jika terus gagal."),
                    parse_mode='HTML',
                )
            except Exception:
                logger.error("Gagal juga mengirim alert admin untuk aktivasi gagal")
            # Sinyal khusus: pemanggil revert status payment ke pending.
            raise MembershipActivationError(str(e)) from e

        tier_info = get_tier_info(payment.tier)
        lang = bot_data.get_user_lang(payment.user_id)

        # Hapus QRIS message
        try:
            await bot_instance.delete_message(
                chat_id=payment.chat_id,
                message_id=payment.message_id
            )
        except Exception:
            pass

        # Kirim notif sukses sebagai message baru
        success_msg = (f"✅ <b>{'Pembayaran Berhasil!' if lang == 'id' else 'Payment Successful!'}</b>\n\n"
                      f"{'Membership Anda telah diupgrade ke:' if lang == 'id' else 'Your membership has been upgraded to:'}\n"
                      f"{tier_info['emoji']} <b>{tier_info['name']}</b>\n\n"
                      f"📅 {'Berlaku hingga:' if lang == 'id' else 'Valid until:'} {member.expires_at} WIB\n"
                      f"📈 {'Limit:' if lang == 'id' else 'Limit:'} {tier_info['limit']} {'download/hari' if lang == 'id' else 'downloads/day'}\n\n"
                      f"{'Terima kasih telah berlangganan!' if lang == 'id' else 'Thank you for subscribing!'} 🎉\n\n"
                      f"{'Ketik /start untuk mulai download.' if lang == 'id' else 'Type /start to start downloading.'}")
        
        await bot_instance.send_message(
            chat_id=payment.chat_id,
            text=success_msg,
            parse_mode='HTML',
            message_effect_id='5046509860389126442'  # 🎉 party popper
        )
        
        logger.info(f"Payment completed for user {payment.user_id}, tier: {payment.tier}")
        
        # Notif admin: ada pembelian membership
        username = bot_data.registered_users.get(str(payment.user_id), {}).get('username', str(payment.user_id))
        await notify_admin_membership_purchase(
            user_id=payment.user_id,
            username=username,
            tier=payment.tier,
            amount=payment.total_payment
        )
        
    except MembershipActivationError:
        # Aktivasi membership gagal → propagate agar pemanggil revert ke pending.
        # (alert admin sudah dikirim di titik kegagalan)
        raise
    except Exception as e:
        # Error non-kritis (shop/notif/hapus pesan). Membership sudah/tidaknya
        # ter-aktivasi ditangani blok kritis di atas; sisanya cukup di-log.
        logger.error(f"Error processing payment callback: {e}")

# ================= CALLBACK QUERY HANDLER =================

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk semua callback query"""
    query = update.callback_query
    data = query.data
    
    # Ban check (skip admin callbacks)
    if not data.startswith("admin_") and db.is_banned(query.from_user.id):
        await query.answer("🚫 Akun Anda telah diblokir.", show_alert=True)
        return
    
    if data.startswith("dash_"):
        await handle_dashboard_callback(update, context)
    elif data.startswith("shop_"):
        from src.shop.shop import shop_callback_handler
        await shop_callback_handler(update, context)
    elif data.startswith("tier_"):
        await handle_tier_selection(update, context)
    elif data.startswith("pay_"):
        await handle_payment_confirmation(update, context)
    elif data.startswith("check_"):
        await handle_payment_check(update, context)
    elif data.startswith("cancel_"):
        await handle_payment_cancel(update, context)
    elif data.startswith("admin_"):
        from src.admin.admin import admin_callback_handler
        await admin_callback_handler(update, context)
    else:
        await query.answer("Unknown action")


async def handle_dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle callback dari dashboard buttons"""
    query = update.callback_query
    
    user_id = query.from_user.id
    first_name = query.from_user.first_name or "kak"
    lang = bot_data.get_user_lang(user_id)
    data = query.data
    
    if data == "dash_home":
        await query.answer()
        caption = _build_dashboard_caption(user_id, first_name)
        keyboard = _get_dashboard_keyboard(lang)
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=keyboard)
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=keyboard)
    
    elif data == "dash_lang":
        # Toggle bahasa
        new_lang = "en" if lang == "id" else "id"
        bot_data.set_user_lang(user_id, new_lang)
        
        # Notif bahasa berhasil diganti
        lang_name = "Bahasa Indonesia" if new_lang == "id" else "English"
        await query.answer(f"✅ Language changed to {lang_name}", show_alert=True)
        
        # Rebuild dashboard dengan bahasa baru
        caption = _build_dashboard_caption(user_id, first_name)
        keyboard = _get_dashboard_keyboard(new_lang)
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=keyboard)
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=keyboard)
    
    elif data == "dash_help":
        await query.answer()
        caption = t("help_title", lang) + t("help_body", lang)
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))

    elif data == "dash_referral":
        await query.answer()
        # Bangun link referral dari username bot
        username = getattr(bot_instance, "username", None)
        if not username and bot_instance:
            try:
                username = (await bot_instance.get_me()).username
            except Exception:
                username = None
        link = f"https://t.me/{username}?start=ref_{user_id}" if username else "-"

        stats = db.get_referral_stats(user_id)
        count = stats["referral_count"]
        quota = stats["referral_quota"]
        sisa = stats["referral_sisa"]  # kuota referral yang masih bisa dipakai
        per = db.REFERRALS_PER_QUOTA
        progress = count % per  # sisa menuju kelipatan berikutnya

        caption = t("ref_title", lang) + "\n\n"
        caption += t("ref_body", lang, per=per) + "\n\n"
        caption += t("ref_stats", lang, count=count, quota=quota, sisa=sisa,
                     progress=progress, per=per) + "\n\n"
        caption += t("ref_link", lang, link=link) + "\n\n"

        # Leaderboard global (Top 5) + posisi user — nempel di halaman ini,
        # tanpa menu/paginasi baru.
        caption += t("ref_lb_title", lang) + "\n"
        leaderboard = db.get_referral_leaderboard(limit=5)
        if not leaderboard:
            caption += t("ref_lb_empty", lang) + "\n"
        else:
            medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
            for i, row in enumerate(leaderboard):
                medal = medals[i] if i < len(medals) else f"{i+1}."
                uname = row.get("username") or str(row["user_id"])
                name = _escape_html("@" + uname if row.get("username") else uname)
                caption += t("ref_lb_row", lang, medal=medal, name=name,
                             count=row["referral_count"]) + "\n"
        # Posisi user sendiri
        rank_info = db.get_referral_rank(user_id)
        if rank_info["rank"] > 0:
            caption += "\n" + t("ref_lb_me", lang, rank=rank_info["rank"],
                                total=rank_info["total_referrers"])
        else:
            caption += "\n" + t("ref_lb_me_none", lang)

        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))

    elif data == "dash_upgrade":
        await query.answer()
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"⚡ Daily - {format_price(MEMBERSHIP_PRICES[MembershipTier.DAILY])}", 
                                  callback_data=f"tier_{MembershipTier.DAILY}")],
            [InlineKeyboardButton(f"👑 Monthly - {format_price(MEMBERSHIP_PRICES[MembershipTier.MONTHLY])}", 
                                  callback_data=f"tier_{MembershipTier.MONTHLY}")],
            [InlineKeyboardButton(t("btn_back", lang), callback_data="dash_home")],
        ])
        
        daily_price = format_price(MEMBERSHIP_PRICES[MembershipTier.DAILY])
        monthly_price = format_price(MEMBERSHIP_PRICES[MembershipTier.MONTHLY])
        
        caption = t("upgrade_title", lang) + "\n\n"
        caption += t("upgrade_daily", lang, price=daily_price) + "\n\n"
        caption += t("upgrade_monthly", lang, price=monthly_price) + "\n\n"
        caption += t("upgrade_pick", lang)
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=keyboard)
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=keyboard)
    
    elif data == "dash_activity":
        await query.answer()
        member = membership_manager.get_member(user_id)
        tier = member.get_effective_tier()
        # Pisah tampilan: kuota hari ini = MEMBER, bonus referral baris sendiri.
        _q = db.get_quota_breakdown(user_id)
        remaining_text = str(_q["member_sisa"])
        referral_sisa = _q["referral_sisa"]

        user_info = bot_data.registered_users.get(str(user_id), {})
        first_seen = user_info.get("first_seen", "-")

        caption = t("activity_title", lang) + "\n\n"

        # My Information
        caption += t("activity_myinfo", lang) + "\n"
        caption += t("activity_since", lang, date=first_seen) + "\n"
        caption += t("activity_quota", lang, remaining=remaining_text) + "\n"
        # Baris bonus referral hanya muncul kalau memang masih ada sisa (>=1)
        if referral_sisa >= 1:
            caption += t("activity_ref_bonus", lang, sisa=referral_sisa) + "\n"
        caption += t("activity_today", lang, count=member.download_count) + "\n"
        caption += t("activity_total", lang, count=member.total_downloads) + "\n"
        
        # Queue Status
        caption += "\n" + t("activity_queue_title", lang) + "\n"
        position = download_queue.get_user_position(user_id)
        total_queue = download_queue.get_total()
        if position > 0:
            caption += t("activity_queue_has", lang, position=position, total=total_queue) + "\n"
        else:
            caption += t("activity_queue_empty", lang, total=total_queue) + "\n"
        
        # Download History
        caption += "\n"
        if member.download_history:
            caption += t("activity_recent", lang) + "\n"
            for h in reversed(member.download_history[-5:]):
                # Escape HTML: nama file Scribd bisa mengandung < > & yang, tanpa
                # di-escape, bikin Telegram MENOLAK kirim (entity parse error).
                # Sebelumnya pakai *nama* (Markdown) di parse_mode HTML → salah
                # format & rawan gagal; sekarang <b> dengan escape yang benar.
                name = _escape_html(h.get('file_name', '?')[:30])
                date = _escape_html(h.get('date', '-')[:10])
                caption += f"• <b>{name}</b> ({date})\n"
        else:
            caption += t("activity_no_history", lang) + "\n"
        
        # Global Statistics — pakai data asli (SUM memberships), konsisten dgn dashboard
        caption += "\n" + t("activity_global", lang) + "\n"
        caption += t("dash_docs", lang, count=f"{db.get_download_stats()['lifetime']:,}") + "\n"
        caption += t("dash_users", lang, count=f"{bot_data.get_user_count():,}")
        
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
    
    elif data == "dash_support":
        await query.answer()
        caption = t("support_title", lang) + t("support_body", lang)
        try:
            await query.edit_message_caption(caption=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
        except Exception:
            await query.edit_message_text(text=caption, parse_mode='HTML', reply_markup=_get_back_keyboard(lang))
    
    elif data == "dash_shop":
        await query.answer()
        from src.shop.shop import build_product_list
        text, kb = build_product_list(0, lang)
        try:
            await query.edit_message_caption(caption=text, parse_mode='HTML', reply_markup=kb)
        except Exception:
            await query.edit_message_text(text=text, parse_mode='HTML', reply_markup=kb)


# ================= PAYMENT AUTO WATCHER =================

def _parse_wib_datetime(dt_str: str):
    """Parse 'YYYY-MM-DD HH:MM:SS' (opsional diakhiri 'WIB') menjadi aware datetime WIB."""
    if not dt_str:
        return None
    s = dt_str.strip()
    if s.upper().endswith("WIB"):
        s = s[:-3].strip()
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        return dt.replace(tzinfo=timezone(timedelta(hours=TIMEZONE_OFFSET)))
    except Exception:
        return None

async def payment_auto_watcher(poll_interval: int = 8):
    """Polling status invoice agar chat auto berubah saat pembayaran sukses."""
    await asyncio.sleep(3)
    cleanup_counter = 0  # Cleanup setiap ~6 jam (6*3600/8 = 2700 cycles)
    while True:
        try:
            if not bot_instance:
                await asyncio.sleep(poll_interval)
                continue

            for p in payment_manager.get_pending_payments():
                current = payment_manager.get_payment(p.invoice_id)
                if not current or current.status != "pending":
                    continue

                exp_dt = _parse_wib_datetime(p.expires_at)
                if exp_dt and get_wib_now() >= exp_dt:
                    payment_manager.expire_payment(p.invoice_id)
                    try:
                        user_lang = bot_data.get_user_lang(p.user_id)
                        expired_msg = t("pay_expired", user_lang)
                        try:
                            await bot_instance.delete_message(
                                chat_id=p.chat_id,
                                message_id=p.message_id
                            )
                        except Exception:
                            pass
                        try:
                            await bot_instance.send_message(
                                chat_id=p.chat_id,
                                text=expired_msg,
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                    except Exception as e:
                        logger.error(f"Error editing expired invoice message: {e}")
                    continue

                result = await check_klikqris_status(p.invoice_id)
                if result.get("success") and result.get("status") == "completed":
                    # idempotent guard
                    current = payment_manager.get_payment(p.invoice_id)
                    if current and current.status == "pending":
                        payment_manager.complete_payment(p.invoice_id)
                        try:
                            await on_payment_completed(current)
                        except MembershipActivationError as e:
                            # Aktivasi gagal → revert ke pending; siklus poll
                            # berikutnya akan mencoba lagi (self-healing).
                            payment_manager.revert_to_pending(p.invoice_id)
                            logger.error(f"Aktivasi via poller gagal, revert ke pending: {p.invoice_id}: {e}")

                await asyncio.sleep(0.2)

            # Periodic cleanup (setiap ~6 jam)
            cleanup_counter += 1
            if cleanup_counter >= 2700:  # ~6 jam (2700 * 8 detik)
                cleanup_counter = 0
                # Cleanup payments expired/cancelled > 7 hari
                removed_payments = payment_manager.cleanup_old_payments(max_age_days=7)
                # Cleanup shop orders pending/cancelled/expired > 7 hari
                from src.shop.shop import shop_manager
                removed_orders = shop_manager.cleanup_old_orders(max_age_days=7)
                if removed_payments or removed_orders:
                    logger.info(f"🧹 Auto cleanup: {removed_payments} payments, {removed_orders} orders removed")

        except Exception as e:
            logger.error(f"payment_auto_watcher error: {e}")

        await asyncio.sleep(poll_interval)

# ================= SUBSCRIPTION WATCHER =================

async def subscription_watcher(check_interval_hours: int = 6):
    """Background task: cek subscription Scribd periodik + notif admin."""
    await asyncio.sleep(10)  # tunggu bot ready
    
    while True:
        try:
            if not bot_instance:
                await asyncio.sleep(60)
                continue
            
            # Cek subscription via Selenium (blocking, pakai thread)
            result = await asyncio.to_thread(check_subscription_status)
            
            if result["status"] == "error":
                logger.warning("Subscription check gagal, coba lagi nanti")
                await asyncio.sleep(3600)  # retry 1 jam
                continue
            
            # Update bot_data
            bot_data.subscription_status = result["status"]
            bot_data.subscription_plan = result.get("plan", "")
            bot_data.subscription_expires = result.get("expires_date", "")
            bot_data.subscription_checked_at = get_wib_datetime_str()
            bot_data.save()
            
            now = get_wib_now()
            
            # Notif admin jika subscription expired
            if result["status"] == "expired":
                try:
                    await bot_instance.send_message(
                        chat_id=ADMIN_ID,
                        text=(
                            f"🚨 <b>ALERT: Subscription Scribd Expired!</b>\n\n"
                            f"❌ Subscription sudah tidak aktif.\n"
                            f"📋 Plan: {result.get('plan', '-')}\n"
                            f"📅 Berakhir: {result.get('expires_date', '-')}\n"
                            f"⏰ Dicek: {now.strftime('%d %b %Y, %H:%M WIB')}\n\n"
                            f"⚠️ Bot tidak bisa download sampai subscription diperpanjang!"
                        ),
                        parse_mode='HTML'
                    )
                except Exception as e:
                    logger.error(f"Gagal kirim notif subscription expired: {e}")
            
            elif result["status"] == "cookie_expired":
                logger.warning("Cookie expired saat cek subscription")
            
            elif result["status"] == "active" and result.get("expires_date"):
                # Cek apakah mendekati expired (3 hari sebelum)
                try:
                    from datetime import datetime as dt_cls
                    exp_date = dt_cls.strptime(result["expires_date"], "%Y-%m-%d")
                    days_left = (exp_date - dt_cls.now()).days
                    
                    if 0 < days_left <= 3:
                        await bot_instance.send_message(
                            chat_id=ADMIN_ID,
                            text=(
                                f"⚠️ <b>Subscription Scribd Segera Berakhir!</b>\n\n"
                                f"📋 Plan: {result.get('plan', '-')}\n"
                                f"📅 Berakhir: {result['expires_date']}\n"
                                f"⏳ Sisa: <b>{days_left} hari lagi</b>\n\n"
                                f"Segera perpanjang subscription untuk mencegah gangguan layanan."
                            ),
                            parse_mode='HTML'
                        )
                except Exception as e:
                    logger.error(f"Error hitung sisa hari subscription: {e}")
            
            logger.info(f"📋 Subscription check done: {result['status']}, next check in {check_interval_hours}h")
        
        except Exception as e:
            logger.error(f"subscription_watcher error: {e}")
        
        await asyncio.sleep(check_interval_hours * 3600)
