"""
Renewal Reminder Scheduler
==========================
- Scan user membership yang akan expired dalam 4 hari
- Kirim reminder otomatis (H-3, H-1, H-0)
- Maksimal 3x reminder per user untuk avoid spam

Flow:
  Setiap 1 jam → check user yang expires dalam 96 jam (4 hari)
  Kirim reminder dengan status reminder_count di DB
  Reset reminder_count setelah expiration date

Catatan:
- Teks reminder IKUT bahasa user (t() dari lang.py, key renew_h3/h1/h0).
- Data yang dikirim HANYA yang benar-benar ada di DB (tier, expires_at,
  total_downloads). Tidak ada "download bulan ini" — kolom itu tak ada.
- Tombol perpanjang pakai callback 'dash_upgrade' (buka menu upgrade),
  konsisten dengan alur button, bukan command.
"""

import math
import asyncio
import logging
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)


async def send_renewal_reminders():
    """
    Kirim reminder renewal tiap 1 jam.
    Check user yang expires < 96 jam (4 hari).
    Status reminder sent via DB column 'reminder_sent'.
    """
    while True:
        await asyncio.sleep(3600)  # 1 jam
        
        try:
            from src.core.database import db
            
            # Get all members
            members = db.get_all_members()
            if not members:
                continue
            
            # WIB-consistent: expires_at disimpan sebagai WIB, jadi 'now' dan parse
            # expiry harus WIB juga agar remaining_hours tidak meleset ~7 jam.
            from src.core.database import Database
            now = Database._now_wib()
            reminder_threshold = timedelta(hours=96)  # 4 hari

            reminders_sent = 0
            for m in members:
                if not m.get("expires_at"):
                    continue

                expires_at = Database._parse_wib(m["expires_at"])
                remaining_hours = (expires_at - now).total_seconds() / 3600

                # Hanya process yang belum expired & masih dalam 4 hari ke depan.
                if 0 < remaining_hours <= 96:
                    # reminder_sent dipakai sebagai BITMASK, tiap tahap punya slot
                    # sendiri & independen (tak berantai). Ini penting: pendekatan
                    # lama (gate count berantai + int(hari)) bikin paket Daily dan
                    # user yang beli di tengah siklus TIDAK PERNAH dapat reminder.
                    #   bit 0 (nilai 1) = H-3 sudah dikirim
                    #   bit 1 (nilai 2) = H-1 sudah dikirim
                    #   bit 2 (nilai 4) = H-0 sudah dikirim
                    sent_mask = m.get("reminder_sent", 0) or 0

                    # Tentukan tahap berdasarkan rentang jam (bukan int hari), lalu
                    # pilih tahap paling mendesak yang belum terkirim untuk user ini.
                    # H-0: <=24 jam, H-1: <=48 jam, H-3: <=96 jam.
                    BIT_H3, BIT_H1, BIT_H0 = 1, 2, 4
                    key = None
                    # new_mask: saat suatu tahap dikirim, tandai JUGA semua tahap yg
                    # kurang mendesak sbg "terlewati". Ini mencegah user yg beli dgn
                    # sisa singkat (mis. Daily <24 jam) memborong H-0+H-1+H-3 beruntun
                    # — cukup kirim tahap paling mendesak yg sesuai, sekali saja.
                    new_mask = sent_mask
                    if remaining_hours <= 24 and not (sent_mask & BIT_H0):
                        key = "renew_h0"
                        new_mask = sent_mask | BIT_H0 | BIT_H1 | BIT_H3
                    elif remaining_hours <= 48 and not (sent_mask & BIT_H1):
                        key = "renew_h1"
                        new_mask = sent_mask | BIT_H1 | BIT_H3
                    elif remaining_hours <= 96 and not (sent_mask & BIT_H3):
                        key = "renew_h3"
                        new_mask = sent_mask | BIT_H3

                    if key:
                        # Kirim pesan via bot
                        chat_id = m.get("user_id")
                        username = m.get("username") or str(chat_id)

                        try:
                            import src.core.handlers as handlers
                            from src.core.database import db as bot_db
                            from src.core.models import bot_data
                            from src.core.config import TIER_NAMES
                            from src.utils.lang import t
                            bot_instance = handlers.bot_instance

                            if bot_instance:
                                # Ikut bahasa yang dipilih user
                                lang = bot_data.get_user_lang(chat_id)

                                # Data aktual dari DB (bukan hardcode / fiktif)
                                tier_name = TIER_NAMES.get(m["tier"], m["tier"].capitalize())
                                expires_str = expires_at.strftime("%d %b %Y %H:%M")
                                # Sisa hari dibulatkan ke ATAS (mis. 2.3 hari → "3 hari")
                                # supaya angka di teks H-3 tidak menyesatkan.
                                days_left = max(1, math.ceil(remaining_hours / 24))

                                message = t(
                                    key, lang,
                                    name=username,
                                    tier=tier_name,
                                    days=days_left,
                                    expires=expires_str,
                                    total=m.get("total_downloads", 0) or 0,
                                )

                                # Tombol perpanjang → buka menu upgrade (callback, bukan command)
                                keyboard = InlineKeyboardMarkup([[
                                    InlineKeyboardButton(t("renew_btn", lang), callback_data="dash_upgrade")
                                ]])

                                await bot_instance.send_message(
                                    chat_id=chat_id,
                                    text=message,
                                    parse_mode="HTML",
                                    reply_markup=keyboard,
                                )

                                # Simpan mask baru (tahap ini + tahap kurang
                                # mendesak yg dilewati) supaya tak dikirim ulang.
                                with bot_db._connect() as conn:
                                    conn.execute(
                                        """UPDATE memberships
                                           SET reminder_sent = ?
                                           WHERE user_id = ?""",
                                        (new_mask, chat_id)
                                    )
                                    conn.commit()

                                reminders_sent += 1
                                logger.info(f"✅ Sent renewal reminder '{key}' to @{username}")
                                
                        except Exception as e:
                            logger.error(f"Failed to send reminder to {chat_id}: {e}")
            
            if reminders_sent > 0:
                logger.info(f"🔔 Renewal reminders sent: {reminders_sent} users")
                
        except Exception as e:
            logger.error(f"Renewal reminder scheduler error: {e}")
