"""
Message Formatters
==================
Berisi semua fungsi format pesan untuk user.
All text uses HTML parse mode.
"""

from datetime import datetime

from src.core.config import (
    MembershipTier,
    DOWNLOAD_LIMITS,
    TIER_NAMES,
    TIER_EMOJI,
    TIMEZONE_OFFSET,
)
from src.core.models import UserMembership


def format_membership_status(member: UserMembership) -> str:
    """Format status membership untuk ditampilkan (panel + emoji tier)"""
    tier = member.get_effective_tier()
    tier_name = TIER_NAMES.get(tier, tier)

    tier_emoji_map = {
        MembershipTier.FREE: "⭐",
        MembershipTier.DAILY: "⚡",
        MembershipTier.MONTHLY: "👑",
    }
    tier_emoji = tier_emoji_map.get(tier, "⭐")

    # Exp
    exp_text = "-"
    if tier != MembershipTier.FREE and member.expires_at:
        expires = datetime.strptime(member.expires_at, "%Y-%m-%d %H:%M:%S")
        if member.is_expired():
            exp_text = f"{expires.strftime('%d %b %Y, %H:%M WIB')} (Expired)"
        else:
            exp_text = expires.strftime('%d %b %Y, %H:%M WIB')

    # Kuota
    remaining = member.get_remaining_downloads()
    limit = DOWNLOAD_LIMITS.get(tier, 0)
    quota_text = f"{remaining}/{limit} hari ini"

    # Output panel
    status = (
        "┏ <b>Status membership Anda:</b>\n"
        f"┣ {tier_emoji} <b>Tier : {tier_name}</b>\n"
        f"┣ 📈 <b>Kuota:</b> {quota_text}\n"
        f"┗ 📅 <b>Exp  :</b> {exp_text}"
    )
    return status


def format_queue_status(position: int, total: int) -> str:
    est_time = position
    return (
        f"📋 <b>Request Anda masuk antrian!</b>\n\n"
        f"🔢 Posisi antrian: {position}\n"
        f"👥 Total antrian: {total}\n"
        f"⏱️ Estimasi waktu tunggu: ~{est_time}-{est_time+1} menit\n\n"
        f"Anda akan mendapat notifikasi saat proses download dimulai."
    )


def format_queue_update(position: int, total: int) -> str:
    est_time = position
    return (
        f"📋 <b>Update Antrian</b>\n\n"
        f"🔢 Posisi antrian Anda sekarang: {position}\n"
        f"👥 Total antrian: {total}\n"
        f"⏱️ Estimasi waktu tunggu: ~{est_time}-{est_time+1} menit"
    )


def format_processing() -> str:
    return (
        f"🚀 <b>Giliran Anda!</b>\n\n"
        f"⏳ Sedang memproses download...\n"
        f"Mohon tunggu, proses ini membutuhkan waktu 30-60 detik."
    )


def format_sending() -> str:
    return "📤 <b>Mengirim file...</b>"


def format_already_in_queue(position: int) -> str:
    return (
        f"⚠️ <b>Anda masih memiliki request dalam antrian!</b>\n\n"
        f"🔢 Posisi antrian: {position}\n"
        f"Harap tunggu hingga request sebelumnya selesai."
    )


def format_quota_exceeded(member: UserMembership) -> str:
    tier = member.get_effective_tier()
    limit = DOWNLOAD_LIMITS.get(tier, 0)
    
    msg = (
        f"❌ <b>Kuota Download Habis!</b>\n\n"
        f"Anda sudah menggunakan {limit} kuota download hari ini.\n"
        f"Kuota akan reset pada pukul 00:00 WIB.\n\n"
    )
    
    if tier == MembershipTier.FREE:
        msg += (
            f"💡 <b>Upgrade membership untuk kuota lebih banyak:</b>\n"
            f"• Daily: 5 file/hari\n"
            f"• Monthly: Unlimited download/hari\n\n"
            f"Ketik /upgrade untuk upgrade membership."
        )
    
    return msg


def format_error_cookie_expired() -> str:
    return (
        f"❌ <b>Gagal download!</b>\n\n"
        f"🔐 Session login sudah expired.\n"
        f"Bot memerlukan pembaruan cookie oleh admin.\n\n"
        f"📩 Admin sudah diberitahu.\n"
        f"Silakan coba lagi dalam beberapa saat."
    )


def format_error_document_not_available() -> str:
    return (
        f"❌ <b>Gagal download!</b>\n\n"
        f"📄 Dokumen tidak tersedia untuk didownload.\n\n"
        f"Kemungkinan penyebab:\n"
        f"• Dokumen dihapus oleh pemilik\n"
        f"• Dokumen dibatasi aksesnya\n"
        f"• Link tidak valid\n\n"
        f"Silakan coba link dokumen lain."
    )


def format_error_timeout() -> str:
    return (
        f"❌ <b>Gagal download!</b>\n\n"
        f"⏱️ Koneksi timeout.\n"
        f"Server Scribd tidak merespon.\n\n"
        f"Silakan coba lagi dalam beberapa menit."
    )


def format_error_unknown() -> str:
    return (
        f"❌ <b>Gagal download!</b>\n\n"
        f"Terjadi kesalahan yang tidak diketahui.\n\n"
        f"Silakan coba lagi nanti atau hubungi admin."
    )
