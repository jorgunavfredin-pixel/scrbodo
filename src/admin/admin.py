"""
Admin Panel — Full Inline Button (No Commands)
================================================
- /panel → Dashboard + Menu
- Users sub-menu (paginated)
- Settings sub-menu
- All input via reply (awaiting state)
- All parse_mode='HTML'
"""

import asyncio
import math
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from telegram import Update, Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from src.core.config import (
    ADMIN_ID,
    MembershipTier,
    DOWNLOAD_LIMITS,
    MEMBERSHIP_PRICES,
    MEMBERSHIP_DURATION,
    TIER_NAMES,
    TIER_EMOJI,
    TIMEZONE_OFFSET,
)
from src.core.models import (
    get_wib_now,
    get_wib_datetime_str,
    membership_manager,
    bot_data,
    download_queue,
)
from src.core.database import db
from src.payments.payment import (
    payment_manager,
    format_price,
    get_tier_info,
)

logger = logging.getLogger(__name__)

def _escape_html(text: str) -> str:
    """Escape HTML special chars"""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ===================== HELPERS =====================

def _back_btn(target="admin_main"):
    return [InlineKeyboardButton("⬅️ Kembali", callback_data=target)]


def _get_active_members_count() -> int:
    count = 0
    for uid, m in membership_manager.members.items():
        if m.tier != MembershipTier.FREE and not m.is_expired():
            count += 1
    return count


def _days_left(expires_at: Optional[str]) -> Optional[int]:
    """Sisa hari sampai expired (WIB, dibulatkan ke atas, min 0).

    Return None kalau expires_at kosong/rusak. 0 artinya kurang dari sehari lagi.
    """
    if not expires_at:
        return None
    try:
        exp = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S")
        wib = timezone(timedelta(hours=TIMEZONE_OFFSET))
        exp = exp.replace(tzinfo=wib)
        delta = exp - get_wib_now()
        if delta.total_seconds() <= 0:
            return 0
        return math.ceil(delta.total_seconds() / 86400)
    except Exception:
        return None


def _broadcast_recipients(target: str) -> list:
    """Daftar user_id penerima broadcast sesuai target.

    - 'members' → hanya member berbayar yang MASIH aktif (belum expired).
    - selain itu → semua user terdaftar.
    """
    if target == "members":
        ids = []
        for uid, m in membership_manager.members.items():
            if m.tier != MembershipTier.FREE and not m.is_expired():
                ids.append(uid)
        return ids
    return bot_data.get_all_user_ids()


async def _run_broadcast(query, context, bc: dict):
    """Jalankan broadcast beneran (dipanggil setelah admin klik 'Ya, Kirim').

    bc = {src_chat, src_msg, target}. Kirim via copy_message di background
    supaya bot tetap responsif. Progress diupdate tiap 50 user.
    """
    from src.core.handlers import bot_instance
    target = bc.get("target", "all")
    src_chat = bc["src_chat"]
    src_msg = bc["src_msg"]
    user_ids = _broadcast_recipients(target)
    total = len(user_ids)
    target_label = "👑 Member Aktif" if target == "members" else "👥 Semua User"

    if total == 0:
        await query.edit_message_text(
            "❌ Tidak ada penerima untuk target ini.",
            parse_mode='HTML', reply_markup=_settings_menu_kb())
        return

    await query.edit_message_text(
        f"📢 <b>Mengirim broadcast...</b>\n"
        f"🎯 {target_label}\n👥 Total: {total:,} user\n"
        f"⏳ Berjalan di background, bot tetap aktif.",
        parse_mode='HTML')
    status_msg = query.message

    async def _task():
        ok = 0
        fail = 0
        for i, uid in enumerate(user_ids):
            try:
                await bot_instance.copy_message(
                    chat_id=uid, from_chat_id=src_chat, message_id=src_msg)
                ok += 1
            except Exception:
                fail += 1  # blocked/deactivated/error → skip
            if (i + 1) % 50 == 0:
                try:
                    await status_msg.edit_text(
                        f"📢 <b>Broadcast berjalan...</b>\n"
                        f"🎯 {target_label}\n📊 {i+1:,}/{total:,}\n✅ {ok} | ❌ {fail}",
                        parse_mode='HTML')
                except Exception:
                    pass
            await asyncio.sleep(0.035)  # ~28 msg/detik (aman < limit Telegram)
        try:
            await status_msg.edit_text(
                f"📢 <b>Broadcast Selesai!</b>\n\n"
                f"🎯 {target_label}\n"
                f"✅ Berhasil: {ok:,} user\n"
                f"❌ Gagal/Block: {fail:,} user",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([_back_btn("admin_settings_menu")]))
        except Exception:
            pass

    asyncio.create_task(_task())


# ===================== /panel COMMAND =====================

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Command /panel — Dashboard admin"""
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("⛔ Hanya untuk admin.")
        return
    msg, kb = _build_dashboard()
    await update.message.reply_text(msg, parse_mode='HTML', reply_markup=kb)


def _build_dashboard():
    """Build dashboard text + keyboard."""
    stats = db.get_stats()
    now = get_wib_now()

    # Cookie
    cookie_expired = db.get_bot_state('cookie_expired') == '1'
    cookie_expired_at = db.get_bot_state('cookie_expired_at')
    cookie_updated_at = db.get_bot_state('cookie_updated_at')
    
    if cookie_expired:
        cookie_line = f"└ 🔴 EXPIRED — Sejak: {cookie_expired_at or '-'}"
    else:
        cookie_line = f"└ 🟢 AKTIF — Diperbarui: {cookie_updated_at or '-'}"

    # DUA set stats dari SATU sumber (get_download_stats) — konsisten dgn member.
    _dl = db.get_download_stats()

    # DAILY (reset tiap 00:00 WIB): rate = daily_success / (success+failed)
    _d = _dl['daily']
    daily_success = _d['success']
    daily_failed = _d['failed']
    daily_total = _d['total']
    daily_rate = _d['rate']

    # ALL-TIME: success = dokumen berhasil (SUM total_downloads member),
    # failed = semua kegagalan tercatat, rate = success / (success+failed).
    _a = _dl['alltime']
    at_lifetime = _a['success']   # = dokumen berhasil all-time
    at_success = _a['success']
    at_failed = _a['failed']
    at_total = _a['total']
    at_rate = _a['rate']

    # Users
    total_users = stats['total_users']
    active_members = stats['active_members']

    # Penjualan: shop (produk) & membership dipisah — dua sumber tabel berbeda.
    from src.shop.shop import shop_manager, _format_price
    _shop = shop_manager.get_shop_summary()
    shop_sold = _shop['sold']
    shop_revenue = _shop['revenue']

    _mem = db.get_membership_summary()
    mem_sold = _mem['sold']
    mem_revenue = _mem['revenue']

    text = (
        f"🛠️ <b>Admin Panel</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"🍪 <b>Cookie Status</b>\n"
        f"{cookie_line}\n\n"
        f"📈 <b>Statistik Download</b>\n"
        f"├ 📅 <b>Hari Ini</b>: {daily_success} ✅ / {daily_failed} ❌ ({daily_rate:.1f}%)\n"
        f"├ 📄 <b>All-Time</b>: {at_success:,} ✅ / {at_failed:,} ❌\n"
        f"└ 📈 Rate All-Time: {at_rate:.1f}%\n\n"
        f"🛒 <b>Penjualan Shop</b>\n"
        f"├ 📦 Terjual: {shop_sold:,} pcs\n"
        f"└ 💰 Omzet: Rp {_format_price(shop_revenue)}\n\n"
        f"💳 <b>Penjualan Membership</b>\n"
        f"├ 👑 Terjual: {mem_sold:,}x\n"
        f"└ 💰 Omzet: Rp {_format_price(mem_revenue)}\n\n"
        f"👥 <b>Users &amp; Members</b>\n"
        f"├ 👨‍👨‍👦‍👦 Total User: {total_users:,}\n"
        f"└ 👑 Member Aktif: {active_members}\n\n"
        f"📋 Antrian: {download_queue.get_total()} request\n\n"
        f"⏰ <i>{now.strftime('%d %b %Y, %H:%M WIB')}</i>"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 Users", callback_data="admin_users_menu"),
         InlineKeyboardButton("🔧 Settings", callback_data="admin_settings_menu")],
        [InlineKeyboardButton("🛍️ Kelola Produk", callback_data="admin_products")],
        [InlineKeyboardButton("🔄 Refresh", callback_data="admin_refresh")],
    ])
    return text, keyboard


# ===================== USERS SUB-MENU =====================

def _users_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 Daftar User", callback_data="admin_userlist_0"),
         InlineKeyboardButton("👑 Members", callback_data="admin_memberlist_0")],
        [InlineKeyboardButton("🔍 Search User", callback_data="admin_search_user"),
         InlineKeyboardButton("🏷️ Set Tier", callback_data="admin_set_tier")],
        _back_btn("admin_main"),
    ])


def _build_userlist(page: int):
    """Paginated user list — 20 per page, max 5 slides"""
    users = list(bot_data.registered_users.items())
    users.reverse()  # newest first
    per_page = 20
    max_pages = 5
    total_pages = min(max_pages, max(1, math.ceil(len(users) / per_page)))
    page = max(0, min(page, total_pages - 1))

    start = page * per_page
    end = start + per_page
    page_users = users[start:end]

    text = (
        f"👥 <b>Daftar User</b> ({page+1}/{total_pages})\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💡 Tap user untuk buka profil\n"
    )

    # Tiap user jadi tombol → langsung buka profil (bisa set tier/ban/reset).
    user_btns = []
    row = []
    for i, (uid, info) in enumerate(page_users, start=start+1):
        uname = info.get("username", "Unknown")
        member = membership_manager.get_member(int(uid))
        tier = member.get_effective_tier()
        emoji = TIER_EMOJI.get(tier, "⭐")
        label = f"{emoji} @{uname}"[:28]
        row.append(InlineKeyboardButton(label, callback_data=f"admin_show_profile_{uid}"))
        if len(row) == 2:
            user_btns.append(row); row = []
    if row:
        user_btns.append(row)

    shown = min(len(users), max_pages * per_page)
    text += f"\n👨‍👨‍👦‍👦 Total: {len(users)} users"
    if len(users) > shown:
        text += f"\n💡 Gunakan 🔍 Search User untuk cari user lainnya"

    # Pagination buttons
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"admin_userlist_{page-1}"))
    nav.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"admin_userlist_{page+1}"))

    kb = InlineKeyboardMarkup([*user_btns, nav, _back_btn("admin_users_menu")])
    return text, kb


def _build_memberlist(page: int):
    """Paginated member list — 10 per page"""
    paid = []
    for uid, m in membership_manager.members.items():
        if m.tier != MembershipTier.FREE:
            info = bot_data.registered_users.get(str(uid), {})
            paid.append({"uid": uid, "username": info.get("username", "Unknown"),
                        "tier": m.tier, "expires_at": m.expires_at, "expired": m.is_expired()})

    per_page = 10
    total_pages = max(1, math.ceil(len(paid) / per_page))
    page = max(0, min(page, total_pages - 1))

    start = page * per_page
    end = start + per_page
    page_members = paid[start:end]

    text = (
        f"👑 <b>Member Berbayar</b> ({page+1}/{total_pages})\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💡 Tap member untuk buka profil\n"
    )

    member_btns = []
    if not paid:
        text += "\nBelum ada member berbayar."
    else:
        for m in page_members:
            emoji = TIER_EMOJI.get(m["tier"], "")
            status = "🔴" if m["expired"] else "🟢"
            uname = _escape_html(m["username"])
            left = _days_left(m["expires_at"])
            if m["expired"]:
                exp_line = f"   Exp: {m['expires_at'] or '-'} (expired)\n"
            elif left is not None:
                exp_line = f"   Exp: {m['expires_at'] or '-'} (sisa {left} hari)\n"
            else:
                exp_line = f"   Exp: {m['expires_at'] or '-'}\n"
            text += f"{status} {emoji} @{uname} (<code>{m['uid']}</code>)\n"
            text += exp_line
            label = f"{status} {emoji} @{m['username']}"[:28]
            member_btns.append([InlineKeyboardButton(label, callback_data=f"admin_show_profile_{m['uid']}")])
        text += f"\nTotal: {len(paid)} members"

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"admin_memberlist_{page-1}"))
    nav.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"admin_memberlist_{page+1}"))

    kb = InlineKeyboardMarkup([*member_btns, nav, _back_btn("admin_users_menu")])
    return text, kb


def _build_user_profile(user_id: int):
    """Build detailed user profile with action buttons"""
    info = bot_data.registered_users.get(str(user_id), {})
    member = membership_manager.get_member(user_id)
    tier = member.get_effective_tier()
    tier_info = get_tier_info(tier)

    uname = _escape_html(info.get("username", "Unknown"))
    first_seen = info.get("first_seen", "-")
    is_banned = db.is_banned(user_id)

    # Quota
    limit = DOWNLOAD_LIMITS.get(tier, 1)
    remaining = member.get_remaining_downloads()
    quota = f"{remaining}/{limit}"

    # Status
    if member.tier != MembershipTier.FREE and member.is_expired():
        status_line = "🔴 Expired"
    elif member.tier != MembershipTier.FREE:
        status_line = "🟢 Aktif"
    else:
        status_line = "—"

    text = (
        f"👤 <b>Profil User</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📛 Nama: {_escape_html(info.get('first_name', uname))}\n"
        f"🔗 Username: @{uname}\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"📅 Bergabung: {first_seen}\n\n"
        f"🏷️ Tier: {tier_info['emoji']} {tier_info['name']}\n"
    )
    if member.tier != MembershipTier.FREE:
        left = _days_left(member.expires_at)
        if member.is_expired():
            exp_extra = " (expired)"
        elif left is not None:
            exp_extra = f" (sisa {left} hari)"
        else:
            exp_extra = ""
        text += f"📅 Exp: {member.expires_at or '-'}{exp_extra}\n"
        text += f"📊 Status: {status_line}\n"

    text += (
        f"\n📊 Kuota Hari Ini: {quota}\n"
        f"📄 Total Download: {member.total_downloads} file\n"
        f"🚫 Banned: {'Ya' if is_banned else 'Tidak'}"
    )

    ban_text = "✅ Unban User" if is_banned else "🚫 Ban User"
    ban_data = f"admin_unban_{user_id}" if is_banned else f"admin_ban_{user_id}"

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🏷️ Set Tier", callback_data=f"admin_profile_tier_{user_id}"),
         InlineKeyboardButton("🔄 Reset Kuota", callback_data=f"admin_profile_reset_{user_id}")],
        [InlineKeyboardButton(ban_text, callback_data=ban_data)],
        _back_btn("admin_users_menu"),
    ])
    return text, kb


# ===================== SETTINGS SUB-MENU =====================

def _settings_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🍪 Set Cookie", callback_data="admin_setcookie")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="admin_broadcast")],
        [InlineKeyboardButton("🗑️ Cleanup Payments", callback_data="admin_cleanup")],
        _back_btn("admin_main"),
    ])


# ===================== MAIN CALLBACK HANDLER =====================

async def admin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle semua admin callbacks"""
    query = update.callback_query
    if query.from_user.id != ADMIN_ID:
        await query.answer("⛔ Hanya admin.", show_alert=True)
        return

    data = query.data
    if data == "noop":
        await query.answer()
        return

    await query.answer()

    # ---- Main ----
    if data in ("admin_main", "admin_refresh"):
        text, kb = _build_dashboard()
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    # ---- Users Menu ----
    elif data == "admin_users_menu":
        text = "👥 <b>User Management</b>\n━━━━━━━━━━━━━━━━━━━\nKelola user &amp; membership"
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_users_menu_kb())

    elif data.startswith("admin_userlist_"):
        page = int(data.split("_")[-1])
        text, kb = _build_userlist(page)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_memberlist_"):
        page = int(data.split("_")[-1])
        text, kb = _build_memberlist(page)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == "admin_search_user":
        context.user_data["awaiting"] = "search_user"
        text = "🔍 <b>Search User</b>\n\nKirim Username atau User ID:"
        kb = InlineKeyboardMarkup([_back_btn("admin_users_menu")])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == "admin_set_tier":
        context.user_data["awaiting"] = "set_tier"
        text = (
            "🏷️ <b>Set Tier</b>\n\n"
            "Format: <code>user_id tier</code>\n\n"
            "Tier: <code>free</code> / <code>daily</code> / <code>monthly</code>\n"
            "Atau custom hari: <code>user_id 90</code>\n\n"
            "<b>Contoh:</b>\n"
            "• <code>123456789 daily</code>\n"
            "• <code>123456789 monthly</code>\n"
            "• <code>123456789 90</code>"
        )
        kb = InlineKeyboardMarkup([_back_btn("admin_users_menu")])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    # ---- User Profile Actions ----
    elif data.startswith("admin_profile_tier_"):
        uid = int(data.replace("admin_profile_tier_", ""))
        context.user_data["awaiting"] = None
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("⭐ Free", callback_data=f"admin_do_tier_{uid}_free"),
             InlineKeyboardButton("⚡ Daily", callback_data=f"admin_do_tier_{uid}_daily"),
             InlineKeyboardButton("👑 Monthly", callback_data=f"admin_do_tier_{uid}_monthly")],
            [InlineKeyboardButton("🗓️ Custom Hari", callback_data=f"admin_customdays_{uid}")],
            _back_btn(f"admin_show_profile_{uid}"),
        ])
        text = (
            f"🏷️ <b>Set Tier</b>\n\n"
            f"Pilih tier untuk user <code>{uid}</code>:\n\n"
            f"⭐ Free / ⚡ Daily / 👑 Monthly = durasi default tier.\n"
            f"🗓️ Custom Hari = tentukan sendiri berapa hari (mis. 90)."
        )
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_customdays_"):
        uid = int(data.replace("admin_customdays_", ""))
        context.user_data["awaiting"] = f"custom_days_{uid}"
        text = (
            f"🗓️ <b>Custom Durasi</b>\n\n"
            f"User: <code>{uid}</code>\n\n"
            f"Kirim jumlah hari (angka saja). Contoh: <code>90</code>\n"
            f"Membership jadi 👑 Monthly dengan durasi itu."
        )
        kb = InlineKeyboardMarkup([_back_btn(f"admin_show_profile_{uid}")])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_do_tier_"):
        parts = data.replace("admin_do_tier_", "").split("_")
        uid = int(parts[0])
        tier = parts[1]
        member = membership_manager.set_tier(uid, tier)
        tier_info = get_tier_info(tier)
        text, kb = _build_user_profile(uid)
        await query.edit_message_text(f"✅ Tier <code>{uid}</code> → {tier_info['emoji']} {tier_info['name']}\n\n{text}", parse_mode='HTML', reply_markup=kb)
        # Notify user
        try:
            from src.core.handlers import bot_instance
            await bot_instance.send_message(chat_id=uid,
                text=f"🎉 <b>Membership Anda Diperbarui!</b>\n\n🏷️ Tier: {tier_info['emoji']} {tier_info['name']}\n📈 Limit: {tier_info['limit']} download/hari",
                parse_mode='HTML')
        except Exception: pass

    elif data.startswith("admin_profile_reset_"):
        uid = int(data.replace("admin_profile_reset_", ""))
        member = membership_manager.get_member(uid)
        tier = member.get_effective_tier()
        if tier == MembershipTier.FREE:
            # Free = kuota 1x lifetime (dilacak via total_downloads), tak ada
            # jatah harian buat direset. Kasih 1 kuota bonus (ember referral)
            # supaya user bisa download lagi tanpa mengutak-atik statistik.
            db.add_referral_quota(uid, 1)
            note = "✅ +1 kuota bonus diberikan (user free)"
        else:
            # Berbayar = reset jatah harian → download_count/date dikosongkan.
            db.reset_daily_quota(uid)
            note = "✅ Kuota harian di-reset penuh"
        text, kb = _build_user_profile(uid)
        await query.edit_message_text(f"{note} untuk <code>{uid}</code>\n\n{text}", parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_ban_"):
        uid = int(data.replace("admin_ban_", ""))
        db.ban_user(uid, reason="admin")
        text, kb = _build_user_profile(uid)
        await query.edit_message_text(f"🚫 User <code>{uid}</code> telah di-ban!\n\n{text}", parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_unban_"):
        uid = int(data.replace("admin_unban_", ""))
        db.unban_user(uid)
        text, kb = _build_user_profile(uid)
        await query.edit_message_text(f"✅ User <code>{uid}</code> telah di-unban!\n\n{text}", parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_show_profile_"):
        uid = int(data.replace("admin_show_profile_", ""))
        text, kb = _build_user_profile(uid)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    # ---- Settings Menu ----
    elif data == "admin_settings_menu":
        text = "🔧 <b>Settings</b>\n━━━━━━━━━━━━━━━━━━━\nKonfigurasi bot"
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_settings_menu_kb())

    elif data == "admin_setcookie":
        context.user_data["awaiting"] = "set_cookie"
        text = "🍪 <b>Set Cookie</b>\n\nKirim cookie <code>_scribd_session</code> baru:"
        kb = InlineKeyboardMarkup([_back_btn("admin_settings_menu")])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == "admin_broadcast":
        # Langkah 1: pilih target dulu (semua user vs member aktif saja).
        context.user_data["awaiting"] = None
        text = (
            "📢 <b>Broadcast</b>\n\n"
            "Pilih target penerima:"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👥 Semua User", callback_data="admin_bc_target_all")],
            [InlineKeyboardButton("👑 Member Aktif Saja", callback_data="admin_bc_target_members")],
            _back_btn("admin_settings_menu"),
        ])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data in ("admin_bc_target_all", "admin_bc_target_members"):
        # Langkah 2: target dipilih → minta admin ketik pesannya.
        target = "members" if data == "admin_bc_target_members" else "all"
        context.user_data["bc_target"] = target
        context.user_data["awaiting"] = "broadcast"
        target_label = "👑 Member Aktif" if target == "members" else "👥 Semua User"
        text = (
            f"📢 <b>Broadcast → {target_label}</b>\n\n"
            f"Kirim pesan (teks/foto) yang mau di-broadcast.\n"
            f"Nanti ada preview + konfirmasi sebelum dikirim."
        )
        kb = InlineKeyboardMarkup([_back_btn("admin_broadcast")])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == "admin_bc_confirm":
        # Langkah 4: admin klik "Ya, Kirim" → jalankan broadcast.
        bc = context.user_data.get("bc_pending")
        if not bc:
            await query.edit_message_text(
                "⚠️ Data broadcast sudah tidak ada (mungkin sudah dikirim/expired).",
                parse_mode='HTML', reply_markup=_settings_menu_kb())
        else:
            context.user_data["bc_pending"] = None
            await _run_broadcast(query, context, bc)

    elif data == "admin_bc_cancel":
        context.user_data["bc_pending"] = None
        context.user_data["awaiting"] = None
        await query.edit_message_text(
            "❌ Broadcast dibatalkan.", parse_mode='HTML', reply_markup=_settings_menu_kb())

    elif data == "admin_cleanup":
        # Pakai cleanup_old_payments() — hapus dari memory DAN DB sekaligus.
        # (Loop manual + save() lama cuma bersihin memory; DB tetap numpuk.)
        removed = payment_manager.cleanup_old_payments(max_age_days=7)
        text = (
            f"🗑️ <b>Cleanup Payments</b>\n\n"
            f"✅ Berhasil menghapus {removed} data lama (memory + DB).\n"
            f"📊 Sisa data payment (memory): {len(payment_manager.payments)}"
        )
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_settings_menu_kb())

    # ---- Product Management ----
    elif data == "admin_products":
        from src.shop.shop import shop_manager, _escape_html, _format_price
        products = shop_manager.get_all_products()
        text = "📦 <b>Manajemen Produk &amp; Stok</b>\n\n"
        if not products:
            text += "Belum ada produk.\n"
        else:
            for i, p in enumerate(products, 1):
                status = "✅" if p.active else "⏸"
                text += f"{i}. {status} {_escape_html(p.get_name('id'))} — Stok: {len(p.stock)}\n"
        buttons = [[InlineKeyboardButton(f"📦 {p.get_name('id')}", callback_data=f"admin_pv_{p.id}")] for p in products]
        buttons.append([InlineKeyboardButton("➕ Tambah Produk", callback_data="admin_prod_add")])
        buttons.append(_back_btn("admin_main"))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(buttons))

    elif data.startswith("admin_pv_"):
        pid = data.replace("admin_pv_", "")
        from src.shop.shop import shop_manager, _escape_html, _format_price
        p = shop_manager.get_product(pid)
        if not p: return
        status = "✅ Aktif" if p.active else "⏸ Nonaktif"
        disc_info = "OFF"
        if p.qty_discounts:
            disc_info = ", ".join(f"{d['min_qty']}+ pcs: {d['percent']}%" for d in p.qty_discounts)
        text = (f"⚙️ <b>{_escape_html(p.get_name('id'))}</b>\n\n"
            f"├ 🇮🇩 Nama ID: {_escape_html(p.get_name('id'))}\n"
            f"├ 🇬🇧 Nama EN: {_escape_html(p.get_name('en'))}\n"
            f"├ 💰 Harga: <b>Rp {_format_price(p.price)}</b>\n"
            f"├ 📦 Stok: <b>{len(p.stock)}</b>\n"
            f"├ 📋 Status: {status}\n"
            f"├ 📝 Desk ID: {_escape_html(p.get_desc('id') or '-')}\n"
            f"├ 📝 Desk EN: {_escape_html(p.get_desc('en') or '-')}\n"
            f"└ 🏷 Diskon: {disc_info}")
        toggle_txt = "⏸ OFF" if p.active else "✅ ON"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📦 Kelola Stok", callback_data=f"admin_pstock_{pid}")],
            [InlineKeyboardButton("✏️ Nama", callback_data=f"admin_pe_name_{pid}"),
             InlineKeyboardButton("💰 Harga", callback_data=f"admin_pe_price_{pid}"),
             InlineKeyboardButton("📝 Desk", callback_data=f"admin_pe_desc_{pid}")],
            [InlineKeyboardButton("🏷 Diskon", callback_data=f"admin_pe_disc_{pid}"),
             InlineKeyboardButton(toggle_txt, callback_data=f"admin_ptoggle_{pid}")],
            [InlineKeyboardButton("🗑 Hapus", callback_data=f"admin_pdel_{pid}"),
             InlineKeyboardButton("⬅️ Kembali", callback_data="admin_products")],
        ])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == "admin_prod_add":
        context.user_data["awaiting"] = "add_product"
        text = ("➕ <b>Tambah Produk</b>\n\n"
            "Format:\n"
            "<code>nama_id|nama_en|harga|desk_id|desk_en</code>\n\n"
            "<b>Contoh:</b>\n"
            "<code>AKUN SCRIBD PREMIUM 1 BULAN|SCRIBD PREMIUM ACCOUNT 1 MONTH|35000|Akun shared 30 hari|Shared account 30 days</code>")
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn("admin_products")]))

    # Edit fields
    elif data.startswith("admin_pe_name_"):
        pid = data.replace("admin_pe_name_","")
        context.user_data["awaiting"] = f"edit_prod_name_{pid}"
        text = ("✏️ <b>Edit Nama</b>\n\nFormat: <code>nama_id|nama_en</code>\n\n"
            "Contoh: <code>AKUN SCRIBD 1 BULAN|SCRIBD ACCOUNT 1 MONTH</code>")
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))

    elif data.startswith("admin_pe_price_"):
        pid = data.replace("admin_pe_price_","")
        context.user_data["awaiting"] = f"edit_prod_price_{pid}"
        await query.edit_message_text("💰 Kirim harga baru (angka Rupiah):", reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))

    elif data.startswith("admin_pe_desc_"):
        pid = data.replace("admin_pe_desc_","")
        context.user_data["awaiting"] = f"edit_prod_desc_{pid}"
        text = ("📝 <b>Edit Deskripsi</b>\n\nFormat: <code>desk_id|desk_en</code>\n\n"
            "Contoh: <code>Akun shared 30 hari|Shared account 30 days</code>")
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))

    elif data.startswith("admin_pe_disc_"):
        pid = data.replace("admin_pe_disc_","")
        context.user_data["awaiting"] = f"edit_prod_disc_{pid}"
        text = ("💰 <b>Diskon Bulk Order</b>\n\n"
            "Kirim tier diskon (1 per baris):\nFormat: <code>min_qty:persen</code>\n\n"
            "Contoh:\n<code>2:10\n5:20\n10:30</code>\n\nKirim <code>0</code> untuk matikan diskon.")
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))

    # Toggle active
    elif data.startswith("admin_ptoggle_"):
        pid = data.replace("admin_ptoggle_","")
        from src.shop.shop import shop_manager
        p = shop_manager.get_product(pid)
        if p:
            shop_manager.update_product(pid, active=not p.active)
            await query.answer("⏸ Dinonaktifkan" if p.active else "✅ Diaktifkan")
        # Re-render product list
        from src.shop.shop import shop_manager as sm, _escape_html
        products = sm.get_all_products()
        text = "📦 <b>Manajemen Produk &amp; Stok</b>\n\n"
        for i, p2 in enumerate(products, 1):
            st = "✅" if p2.active else "⏸"
            text += f"{i}. {st} {_escape_html(p2.get_name('id'))} — Stok: {len(p2.stock)}\n"
        buttons = [[InlineKeyboardButton(f"📦 {p2.get_name('id')}", callback_data=f"admin_pv_{p2.id}")] for p2 in products]
        buttons.append([InlineKeyboardButton("➕ Tambah Produk", callback_data="admin_prod_add")])
        buttons.append(_back_btn("admin_main"))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(buttons))

    # Delete confirm
    elif data.startswith("admin_pdel_"):
        pid = data.replace("admin_pdel_","")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Ya, Hapus", callback_data=f"admin_pfixdel_{pid}")],
            [InlineKeyboardButton("❌ Batal", callback_data=f"admin_pv_{pid}")],
        ])
        await query.edit_message_text("⚠️ <b>Yakin hapus produk ini?</b>\n\nSemua stok juga akan dihapus.", parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_pfixdel_"):
        pid = data.replace("admin_pfixdel_","")
        from src.shop.shop import shop_manager
        shop_manager.delete_product(pid)
        await query.answer("✅ Produk dihapus")
        # Re-render
        from src.shop.shop import shop_manager as sm, _escape_html
        products = sm.get_all_products()
        text = "📦 <b>Manajemen Produk &amp; Stok</b>\n\n"
        if not products: text += "Belum ada produk.\n"
        else:
            for i, p in enumerate(products, 1):
                st = "✅" if p.active else "⏸"
                text += f"{i}. {st} {_escape_html(p.get_name('id'))} — Stok: {len(p.stock)}\n"
        buttons = [[InlineKeyboardButton(f"📦 {p.get_name('id')}", callback_data=f"admin_pv_{p.id}")] for p in products]
        buttons.append([InlineKeyboardButton("➕ Tambah Produk", callback_data="admin_prod_add")])
        buttons.append(_back_btn("admin_main"))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(buttons))

    # Stock management
    elif data.startswith("admin_pstock_"):
        pid = data.replace("admin_pstock_","")
        from src.shop.shop import shop_manager, _escape_html
        p = shop_manager.get_product(pid)
        if not p: return
        text = f"📦 <b>Stok: {_escape_html(p.get_name('id'))}</b>\n\n📊 Tersedia: {len(p.stock)} item"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Tambah Stok", callback_data=f"admin_psadd_{pid}")],
            [InlineKeyboardButton("👀 Lihat Stok", callback_data=f"admin_psview_{pid}")],
            [InlineKeyboardButton("🗑 Hapus Semua", callback_data=f"admin_psclear_{pid}")],
            _back_btn(f"admin_pv_{pid}"),
        ])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_psadd_"):
        pid = data.replace("admin_psadd_","")
        context.user_data["awaiting"] = f"add_stock_{pid}"
        text = ("➕ <b>Tambah Stok</b>\n\nKirim data stok (1 akun per baris):\n\n"
            "Contoh:\n<code>email@gmail.com|password123\nemail2@gmail.com|pass456</code>")
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pstock_{pid}")]))

    elif data.startswith("admin_psview_"):
        pid = data.replace("admin_psview_","")
        from src.shop.shop import shop_manager, _escape_html
        p = shop_manager.get_product(pid)
        if not p or not p.stock:
            await query.answer("📦 Stok kosong.", show_alert=True); return
        text = f"📝 <b>Daftar Stok</b> ({len(p.stock)} item)\n\n"
        for i, s in enumerate(p.stock[:20], 1):
            text += f"{i}. <code>{_escape_html(s[:40])}</code>\n"
        if len(p.stock) > 20: text += f"\n... dan {len(p.stock)-20} lainnya"
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pstock_{pid}")]))

    elif data.startswith("admin_psclear_"):
        pid = data.replace("admin_psclear_","")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Ya, Hapus Semua", callback_data=f"admin_psfixclear_{pid}")],
            [InlineKeyboardButton("❌ Batal", callback_data=f"admin_pstock_{pid}")],
        ])
        await query.edit_message_text("⚠️ <b>Hapus SEMUA stok?</b>\n\nAksi ini tidak bisa dibatalkan!", parse_mode='HTML', reply_markup=kb)

    elif data.startswith("admin_psfixclear_"):
        pid = data.replace("admin_psfixclear_","")
        from src.shop.shop import shop_manager
        shop_manager.clear_stock(pid)
        await query.answer("✅ Semua stok dihapus")
        # Back to stock menu
        from src.shop.shop import shop_manager as sm, _escape_html
        p = sm.get_product(pid)
        text = f"📦 <b>Stok: {_escape_html(p.get_name('id'))}</b>\n\n📊 Tersedia: {len(p.stock)} item"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Tambah Stok", callback_data=f"admin_psadd_{pid}")],
            [InlineKeyboardButton("👀 Lihat Stok", callback_data=f"admin_psview_{pid}")],
            [InlineKeyboardButton("🗑 Hapus Semua", callback_data=f"admin_psclear_{pid}")],
            _back_btn(f"admin_pv_{pid}"),
        ])
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

# ===================== ADMIN MESSAGE HANDLER =====================

async def admin_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle admin text input (awaiting state)"""
    if update.effective_user.id != ADMIN_ID:
        return False  # Not handled, pass to next handler

    awaiting = context.user_data.get("awaiting")
    if not awaiting:
        return False

    # Support both text and photo (caption) messages
    text_input = (update.message.text or update.message.caption or "").strip()
    
    # Broadcast doesn't need text_input validation — it uses copy_message
    if awaiting != "broadcast" and not text_input:
        return False
    
    context.user_data["awaiting"] = None

    # ---- Search User ----
    if awaiting == "search_user":
        target = text_input.replace("@", "").strip()
        found_uid = None

        # 1) Coba sebagai ID persis
        try:
            uid = int(target)
            if str(uid) in bot_data.registered_users:
                found_uid = uid
        except ValueError:
            pass

        # 2) Username persis (prioritas kalau ada yang cocok tepat)
        if not found_uid:
            for uid_str, info in bot_data.registered_users.items():
                if info.get("username", "").lower() == target.lower():
                    found_uid = int(uid_str)
                    break

        # 3) Kalau belum ketemu → cari yang MENGANDUNG kata kunci (partial),
        # cocokkan ke username maupun nama depan. Kumpulkan max 20 hasil.
        matches = []
        if not found_uid and target:
            key = target.lower()
            for uid_str, info in bot_data.registered_users.items():
                uname = (info.get("username", "") or "").lower()
                fname = (info.get("first_name", "") or "").lower()
                if key in uname or key in fname:
                    matches.append((uid_str, info))
                    if len(matches) >= 20:
                        break

        if found_uid:
            text, kb = _build_user_profile(found_uid)
            await update.message.reply_text(text, parse_mode='HTML', reply_markup=kb)
        elif matches:
            # Banyak kandidat → tampilkan sebagai tombol, tap buat buka profil.
            text = (
                f"🔍 <b>Hasil Pencarian</b> \"{_escape_html(target)}\"\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"Ketemu {len(matches)} user. Tap untuk buka profil:\n"
            )
            btns = []
            for uid_str, info in matches:
                uname = info.get("username", "Unknown")
                member = membership_manager.get_member(int(uid_str))
                emoji = TIER_EMOJI.get(member.get_effective_tier(), "⭐")
                label = f"{emoji} @{uname}"[:28]
                btns.append([InlineKeyboardButton(label, callback_data=f"admin_show_profile_{uid_str}")])
            btns.append(_back_btn("admin_users_menu"))
            await update.message.reply_text(text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(btns))
        else:
            kb = InlineKeyboardMarkup([_back_btn("admin_users_menu")])
            await update.message.reply_text(f"❌ User <code>{_escape_html(target)}</code> tidak ditemukan.", parse_mode='HTML', reply_markup=kb)
        return True

    # ---- Set Tier ----
    elif awaiting == "set_tier":
        parts = text_input.split()
        if len(parts) < 2:
            await update.message.reply_text("❌ Format salah. Contoh: <code>123456789 daily</code>", parse_mode='HTML')
            return True
        # Parse user_id dulu (terpisah) agar pesan error tidak menyesatkan (B3)
        try:
            uid = int(parts[0])
        except ValueError:
            await update.message.reply_text("❌ User ID harus angka.", parse_mode='HTML')
            return True

        tier_input = parts[1].lower()
        try:
            if tier_input in [MembershipTier.FREE, MembershipTier.DAILY, MembershipTier.MONTHLY]:
                member = membership_manager.set_tier(uid, tier_input)
                tier_info = get_tier_info(tier_input)
                msg = f"✅ User <code>{uid}</code> → {tier_info['emoji']} {tier_info['name']}"
            else:
                # Selain nama tier, input dianggap jumlah hari Monthly — wajib angka > 0 (B1)
                try:
                    days = int(tier_input)
                except ValueError:
                    await update.message.reply_text(
                        "❌ Tier tidak dikenal. Gunakan <code>free</code>/<code>daily</code>/<code>monthly</code>, "
                        "atau jumlah hari (angka positif). Contoh: <code>123456789 30</code>",
                        parse_mode='HTML')
                    return True
                if days <= 0:
                    await update.message.reply_text(
                        "❌ Jumlah hari harus angka positif. Contoh: <code>123456789 30</code>",
                        parse_mode='HTML')
                    return True
                member = membership_manager.set_tier(uid, MembershipTier.MONTHLY, duration_days=days)
                msg = f"✅ User <code>{uid}</code> → 👑 Monthly ({days} hari)"

            if member.expires_at:
                msg += f"\n📅 Exp: {member.expires_at}"

            kb = InlineKeyboardMarkup([_back_btn("admin_users_menu")])
            await update.message.reply_text(msg, parse_mode='HTML', reply_markup=kb)
            # Notify user
            try:
                from src.core.handlers import bot_instance
                tier_info = get_tier_info(member.tier)
                await bot_instance.send_message(chat_id=uid,
                    text=f"🎉 <b>Membership Anda Diperbarui!</b>\n\n🏷️ Tier: {tier_info['emoji']} {tier_info['name']}\n📈 Limit: {tier_info['limit']} download/hari",
                    parse_mode='HTML')
            except Exception: pass
        except Exception as e:
            await update.message.reply_text(f"❌ Gagal set tier: <code>{_escape_html(str(e))}</code>", parse_mode='HTML')
        return True

    # ---- Custom Days (dari tombol profil) ----
    elif awaiting.startswith("custom_days_"):
        uid = int(awaiting.replace("custom_days_", ""))
        try:
            days = int(text_input.strip())
            if days <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text(
                "❌ Masukkan jumlah hari berupa angka positif. Contoh: <code>90</code>",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_show_profile_{uid}")]))
            return True
        member = membership_manager.set_tier(uid, MembershipTier.MONTHLY, duration_days=days)
        msg = f"✅ User <code>{uid}</code> → 👑 Monthly ({days} hari)"
        if member.expires_at:
            msg += f"\n📅 Exp: {member.expires_at}"
        kb = InlineKeyboardMarkup([_back_btn(f"admin_show_profile_{uid}")])
        await update.message.reply_text(msg, parse_mode='HTML', reply_markup=kb)
        # Notify user
        try:
            from src.core.handlers import bot_instance
            tier_info = get_tier_info(member.tier)
            await bot_instance.send_message(chat_id=uid,
                text=f"🎉 <b>Membership Anda Diperbarui!</b>\n\n🏷️ Tier: {tier_info['emoji']} {tier_info['name']}\n📈 Limit: {tier_info['limit']} download/hari",
                parse_mode='HTML')
        except Exception: pass
        return True

    # ---- Set Cookie ----
    elif awaiting == "set_cookie":
        bot_data.cookie_session = text_input
        bot_data.cookie_updated_at = get_wib_datetime_str()
        bot_data.cookie_expired = False
        bot_data.cookie_expired_at = ""
        bot_data.last_admin_notif = ""
        bot_data.save()
        await update.message.reply_text(
            f"✅ <b>Cookie Berhasil Diperbarui!</b>\n\n🕐 Waktu: {bot_data.cookie_updated_at}\n🔄 Bot kembali aktif.",
            parse_mode='HTML', reply_markup=InlineKeyboardMarkup([_back_btn("admin_settings_menu")])
        )
        logger.info("✅ Cookie diperbarui oleh admin")
        return True

    # ---- Broadcast (langkah 3: simpan pesan → preview + konfirmasi) ----
    elif awaiting == "broadcast":
        target = context.user_data.get("bc_target", "all")
        # Hitung berapa penerima buat ditampilkan di preview.
        recipients = _broadcast_recipients(target)
        total = len(recipients)
        if total == 0:
            await update.message.reply_text(
                "❌ Tidak ada penerima untuk target ini.",
                reply_markup=_settings_menu_kb())
            return True

        # Simpan sumber pesan (copy_message dari sini saat konfirmasi).
        context.user_data["bc_pending"] = {
            "src_chat": update.effective_chat.id,
            "src_msg": update.message.message_id,
            "target": target,
        }
        target_label = "👑 Member Aktif" if target == "members" else "👥 Semua User"
        # Preview: tampilkan salinan pesan yang bakal dikirim + tombol konfirmasi.
        await update.message.reply_text(
            f"📢 <b>Konfirmasi Broadcast</b>\n\n"
            f"🎯 Target: {target_label}\n"
            f"👥 Penerima: {total:,} user\n\n"
            f"⬇️ Pesan yang akan dikirim (preview di bawah). Lanjut kirim?",
            parse_mode='HTML')
        try:
            # Preview persis seperti yang user terima (teks/foto/caption).
            from src.core.handlers import bot_instance
            await bot_instance.copy_message(
                chat_id=update.effective_chat.id,
                from_chat_id=update.effective_chat.id,
                message_id=update.message.message_id)
        except Exception:
            pass
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Ya, Kirim", callback_data="admin_bc_confirm"),
             InlineKeyboardButton("❌ Batal", callback_data="admin_bc_cancel")],
        ])
        await update.message.reply_text(
            "Pilih aksi:", reply_markup=kb)
        return True

    # ---- Add Product ----
    elif awaiting == "add_product":
        from src.shop.shop import shop_manager, _escape_html, _format_price
        parts = text_input.split("|")
        if len(parts) < 3:
            await update.message.reply_text("❌ Format: <code>nama_id|nama_en|harga|desk_id|desk_en</code>", parse_mode='HTML')
            return True
        name_id = parts[0].strip()
        name_en = parts[1].strip()
        try: price = int(parts[2].strip())
        except ValueError:
            await update.message.reply_text("❌ Harga harus angka.", parse_mode='HTML'); return True
        desc_id = parts[3].strip() if len(parts) > 3 else ""
        desc_en = parts[4].strip() if len(parts) > 4 else ""
        product = shop_manager.add_product(name_id, name_en, price, desc_id, desc_en)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📦 Lihat Produk", callback_data=f"admin_pv_{product.id}")], _back_btn("admin_products")])
        await update.message.reply_text(
            f"✅ <b>Produk Ditambahkan!</b>\n\n🆔 ID: <code>{product.id}</code>\n"
            f"🇮🇩 {_escape_html(name_id)}\n🇬🇧 {_escape_html(name_en)}\n💰 Rp {_format_price(product.price)}",
            parse_mode='HTML', reply_markup=kb)
        return True

    # ---- Edit Product Fields ----
    elif awaiting.startswith("edit_prod_"):
        from src.shop.shop import shop_manager, _escape_html, _format_price
        rest = awaiting.replace("edit_prod_", "")
        # format: field_productid
        if rest.startswith("name_"):
            pid = rest.replace("name_", "")
            name_parts = text_input.strip().split("|")
            name_id = name_parts[0].strip()
            name_en = name_parts[1].strip() if len(name_parts) > 1 else name_id
            shop_manager.update_product(pid, name={"id": name_id, "en": name_en})
            await update.message.reply_text(f"✅ Nama diubah.\n🇮🇩 {_escape_html(name_id)}\n🇬🇧 {_escape_html(name_en)}", parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))
        elif rest.startswith("price_"):
            pid = rest.replace("price_", "")
            try:
                price = int(text_input.strip().replace(".","").replace(",",""))
                shop_manager.update_product(pid, price=price)
                await update.message.reply_text(f"✅ Harga diubah ke Rp {_format_price(price)}",
                    reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))
            except Exception:
                await update.message.reply_text("❌ Harga tidak valid.", parse_mode='HTML')
        elif rest.startswith("desc_"):
            pid = rest.replace("desc_", "")
            desc_parts = text_input.strip().split("|")
            desc_id = desc_parts[0].strip()
            desc_en = desc_parts[1].strip() if len(desc_parts) > 1 else desc_id
            shop_manager.update_product(pid, description={"id": desc_id, "en": desc_en})
            await update.message.reply_text(f"✅ Deskripsi diubah.\n🇮🇩 {_escape_html(desc_id)}\n🇬🇧 {_escape_html(desc_en)}", parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))
        elif rest.startswith("disc_"):
            pid = rest.replace("disc_", "")
            if text_input.strip() == "0":
                shop_manager.update_product(pid, qty_discounts=[])
                await update.message.reply_text("✅ Diskon bulk dimatikan.",
                    reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))
            else:
                tiers = []
                for line in text_input.strip().split("\n"):
                    parts = line.split(":")
                    if len(parts) == 2:
                        try:
                            mq, pct = int(parts[0].strip()), int(parts[1].strip())
                            if mq > 0 and 0 < pct <= 100:
                                tiers.append({"min_qty": mq, "percent": pct})
                        except Exception: pass
                if not tiers:
                    await update.message.reply_text("❌ Format tidak valid.", parse_mode='HTML')
                else:
                    shop_manager.update_product(pid, qty_discounts=tiers)
                    info = "\n".join(f"• {t['min_qty']}+ pcs: {t['percent']}%" for t in tiers)
                    await update.message.reply_text(f"✅ Diskon bulk diset:\n{info}",
                        reply_markup=InlineKeyboardMarkup([_back_btn(f"admin_pv_{pid}")]))
        return True

    # ---- Add Stock (per product) ----
    elif awaiting.startswith("add_stock_"):
        pid = awaiting.replace("add_stock_", "")
        from src.shop.shop import shop_manager, _escape_html
        items = [line.strip() for line in text_input.strip().split("\n") if line.strip()]
        if not items:
            await update.message.reply_text("❌ Data kosong.", parse_mode='HTML'); return True
        product = shop_manager.get_product(pid)
        if not product:
            await update.message.reply_text(f"❌ Produk tidak ditemukan.", parse_mode='HTML'); return True
        added = shop_manager.add_stock(pid, items)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📦 Kelola Stok", callback_data=f"admin_pstock_{pid}")], _back_btn("admin_products")])
        await update.message.reply_text(
            f"✅ {added} item ditambahkan!\n📊 Total stok: {len(product.stock)}",
            parse_mode='HTML', reply_markup=kb)
        return True

    # ---- Shop Manual Qty ----
    elif awaiting.startswith("shop_manual_qty_"):
        pid = awaiting.replace("shop_manual_qty_", "")
        from src.shop.shop import handle_shop_manual_qty
        await handle_shop_manual_qty(update, context, pid)
        return True

    return False
