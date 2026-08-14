"""
Multi-Language Support
======================
ID = Bahasa Indonesia (default)
EN = English
All text uses HTML parse mode.
"""
from src.core.config import DOWNLOAD_LIMITS, MEMBERSHIP_DURATION, MembershipTier

# Shortcuts — semua limit otomatis dari config
_L_FREE = DOWNLOAD_LIMITS.get(MembershipTier.FREE, 1)
_L_DAILY = DOWNLOAD_LIMITS.get(MembershipTier.DAILY, 3)
_L_MONTHLY = DOWNLOAD_LIMITS.get(MembershipTier.MONTHLY, 10)
_D_DAILY = MEMBERSHIP_DURATION.get(MembershipTier.DAILY, 1)
_D_MONTHLY = MEMBERSHIP_DURATION.get(MembershipTier.MONTHLY, 30)

TEXTS = {
    # ===== DASHBOARD =====
    "dash_hello": {
        "id": "<b>Hello</b>, {name} 👋",
        "en": "<b>Hello</b>, {name} 👋",
    },
    "dash_userinfo": {
        "id": " • <b>User Info</b>",
        "en": " • <b>User Info</b>",
    },
    "dash_uid": {
        "id": "└  <b>ID</b>: <code>{uid}</code>",
        "en": "└  <b>ID</b>: <code>{uid}</code>",
    },
    "dash_username": {
        "id": "└  <b>Username</b>: @{username}",
        "en": "└  <b>Username</b>: @{username}",
    },
    "dash_tier": {
        "id": "└  <b>Tier</b>: {tier}",
        "en": "└  <b>Tier</b>: {tier}",
    },
    "dash_limit": {
        "id": "└  <b>Limit</b>: 📊 {remaining} kuota tersisa",
        "en": "└  <b>Limit</b>: 📊 {remaining} quota remaining",
    },
    "dash_ref_bonus": {
        "id": "└  <b>Bonus Referral</b>: 🎁 {sisa} kuota",
        "en": "└  <b>Referral Bonus</b>: 🎁 {sisa} quota",
    },
    "dash_exp": {
        "id": "└  <b>Exp</b>: 📅 {exp} <i>(sisa {days} hari)</i>",
        "en": "└  <b>Exp</b>: 📅 {exp} <i>({days} days left)</i>",
    },
    "dash_total_dl": {
        "id": "└  <b>Total Downloaded</b>: 🗂️ {count} file",
        "en": "└  <b>Total Downloaded</b>: 🗂️ {count} files",
    },
    "dash_ref_teaser": {
        "id": "└  <b>Referral</b>: 🎁 Ajak {need} teman lagi = +1 kuota",
        "en": "└  <b>Referral</b>: 🎁 Invite {need} more friend(s) = +1 quota",
    },
    "dash_stats": {
        "id": " • <b>Statistik Bot</b>",
        "en": " • <b>Bot Statistics</b>",
    },
    "dash_users": {
        "id": "└ 👥 {count} user",
        "en": "└ 👥 {count} users",
    },
    "dash_docs": {
        "id": "└ 📄 {count}+ dokumen berhasil",
        "en": "└ 📄 {count}+ documents downloaded",
    },
    "dash_rate": {
        "id": "└ 📈 {rate}% success rate",
        "en": "└ 📈 {rate}% success rate",
    },
    "dash_sold": {
        "id": "└ 👑 {count} member premium",
        "en": "└ 👑 {count} premium members",
    },
    "dash_shortcuts": {
        "id": " • <b>Shortcuts</b>",
        "en": " • <b>Shortcuts</b>",
    },
    "dash_cta": {
        "id": "🚀 Kirim link Scribd untuk download!",
        "en": "🚀 Send a Scribd link to download!",
    },

    # ===== BUTTONS =====
    "btn_help": {
        "id": "🔍 Cara Pakai",
        "en": "🔍 How to Use",
    },
    "btn_upgrade": {
        "id": "👑 Upgrade",
        "en": "👑 Upgrade",
    },
    "btn_history": {
        "id": "📋 History",
        "en": "📋 History",
    },
    "btn_shop": {
        "id": "🛍️ Shop",
        "en": "🛍️ Shop",
    },
    "btn_lang": {
        "id": "🌏 EN",
        "en": "🌏 ID",
    },
    "btn_support": {
        "id": "📞 Bantuan",
        "en": "📞 Help",
    },
    "btn_back": {
        "id": "⬅️ Kembali",
        "en": "⬅️ Back",
    },
    "btn_referral": {
        "id": "🎁 Referral",
        "en": "🎁 Referral",
    },

    # ===== REFERRAL PAGE =====
    "ref_title": {
        "id": "🎁 <b>Program Referral</b>",
        "en": "🎁 <b>Referral Program</b>",
    },
    "ref_body": {
        "id": ("Ajak teman pakai bot ini dan dapatkan <b>kuota download gratis</b>!\n\n"
               "• Bagikan link referral kamu di bawah.\n"
               "• Setiap teman yang <b>join lewat link</b> kamu terhitung 1 referral.\n"
               "• Setiap <b>{per} referral</b> berhasil = <b>+1 kuota download</b> (otomatis & bisa menumpuk).\n"
               "• Kuota referral berlaku untuk <b>semua tier</b>, <b>permanen</b> (tak hangus) sampai dipakai — jadi tambahan di atas jatah harianmu."),
        "en": ("Invite friends to use this bot and earn <b>free download quota</b>!\n\n"
               "• Share your referral link below.\n"
               "• Each friend who <b>joins via your link</b> counts as 1 referral.\n"
               "• Every <b>{per} referrals</b> = <b>+1 download quota</b> (automatic & stackable).\n"
               "• Referral quota works on <b>all tiers</b>, is <b>permanent</b> (never expires) until used — an add-on on top of your daily allowance."),
    },
    "ref_stats": {
        "id": ("📊 <b>Statistik kamu</b>\n"
               "└ Total referral: <b>{count}</b>\n"
               "└ Kuota referral tersisa: <b>{sisa}</b> (total didapat: {quota})\n"
               "└ Menuju kuota berikutnya: <b>{progress}/{per}</b>"),
        "en": ("📊 <b>Your stats</b>\n"
               "└ Total referrals: <b>{count}</b>\n"
               "└ Referral quota left: <b>{sisa}</b> (total earned: {quota})\n"
               "└ To next quota: <b>{progress}/{per}</b>"),
    },
    "ref_link": {
        "id": "🔗 <b>Link referral kamu</b>:\n<code>{link}</code>",
        "en": "🔗 <b>Your referral link</b>:\n<code>{link}</code>",
    },
    "ref_lb_title": {
        "id": "🏆 <b>Top Pengajak</b>",
        "en": "🏆 <b>Top Inviters</b>",
    },
    "ref_lb_row": {
        "id": "{medal} {name} — <b>{count}</b> teman",
        "en": "{medal} {name} — <b>{count}</b> friends",
    },
    "ref_lb_empty": {
        "id": "Belum ada yang mengajak teman. Jadi yang pertama! 🚀",
        "en": "No inviters yet. Be the first! 🚀",
    },
    "ref_lb_me": {
        "id": "👉 Peringkat kamu: <b>#{rank}</b> dari {total} pengajak",
        "en": "👉 Your rank: <b>#{rank}</b> of {total} inviters",
    },
    "ref_lb_me_none": {
        "id": "👉 Kamu belum masuk papan peringkat — ajak teman pertamamu!",
        "en": "👉 You're not on the board yet — invite your first friend!",
    },
    "ref_notif_joined": {
        "id": "✅ <b>Seseorang bergabung lewat undanganmu!</b>\nProgress kuota berikutnya: <b>{progress}/{per}</b>",
        "en": "✅ <b>Someone joined via your invite!</b>\nProgress to next quota: <b>{progress}/{per}</b>",
    },
    "ref_notif_reward": {
        "id": "🎉 <b>+1 kuota download!</b> Total kuota referral kamu sekarang: <b>{quota}</b>",
        "en": "🎉 <b>+1 download quota!</b> Your total referral quota is now: <b>{quota}</b>",
    },

    # ===== HELP PAGE =====
    "help_title": {
        "id": "🔍 <b>Cara Pakai Bot</b>",
        "en": "🔍 <b>How to Use</b>",
    },
    "help_body": {
        "id": (
            "\n\n<b>Langkah-langkah:</b>\n"
            "1️⃣ Buka Scribd di browser\n"
            "2️⃣ Salin link dokumen\n"
            "3️⃣ Kirim link ke chat bot ini\n"
            "4️⃣ Tunggu 30-60 detik\n"
            "5️⃣ File otomatis dikirim! ✅\n\n"
            "<b>Format Link:</b>\n"
            "• <code>scribd.com/doc/123456/...</code>\n"
            "• <code>scribd.com/document/123456/...</code>\n\n"
            "<b>Tiers &amp; Kuota:</b>\n"
            f"⭐ Free — {_L_FREE} file/hari\n"
            f"⚡ Daily — {_L_DAILY} file/hari\n"
            f"👑 Monthly — {_L_MONTHLY} file/hari\n\n"
            "<b>🎁 Kuota Gratis:</b>\n"
            "Ajak teman lewat menu 🎁 Referral — tiap teman yang join lewat link kamu "
            "bikin kamu makin dekat ke <b>+1 kuota gratis</b> (berlaku semua tier, permanen)."
        ),
        "en": (
            "\n\n<b>Steps:</b>\n"
            "1️⃣ Open Scribd in your browser\n"
            "2️⃣ Copy the document link\n"
            "3️⃣ Send the link to this bot\n"
            "4️⃣ Wait 30-60 seconds\n"
            "5️⃣ File sent automatically! ✅\n\n"
            "<b>Supported Links:</b>\n"
            "• <code>scribd.com/doc/123456/...</code>\n"
            "• <code>scribd.com/document/123456/...</code>\n\n"
            "<b>Tiers &amp; Quota:</b>\n"
            f"⭐ Free — {_L_FREE} file/day\n"
            f"⚡ Daily — {_L_DAILY} files/day\n"
            f"👑 Monthly — {_L_MONTHLY} files/day\n\n"
            "<b>🎁 Free Quota:</b>\n"
            "Invite friends via the 🎁 Referral menu — each friend who joins through "
            "your link brings you closer to <b>+1 free quota</b> (works on all tiers, permanent)."
        ),
    },

    # ===== UPGRADE PAGE =====
    "upgrade_title": {
        "id": "👑 <b>Upgrade Membership</b>",
        "en": "👑 <b>Upgrade Membership</b>",
    },
    "upgrade_daily": {
        "id": f"<b>⚡ Daily</b>\n• {_L_DAILY} file per hari — {{price}}\n• Berlaku {_D_DAILY * 24} jam",
        "en": f"<b>⚡ Daily</b>\n• {_L_DAILY} files per day — {{price}}\n• Valid for {_D_DAILY * 24} hours",
    },
    "upgrade_monthly": {
        "id": f"<b>👑 Monthly</b>\n• {_L_MONTHLY} file per hari — {{price}}\n• Berlaku {_D_MONTHLY} hari",
        "en": f"<b>👑 Monthly</b>\n• {_L_MONTHLY} files per day — {{price}}\n• Valid for {_D_MONTHLY} days",
    },
    "upgrade_pick": {
        "id": "Pilih paket di bawah:",
        "en": "Choose a plan below:",
    },

    # ===== ACTIVITY PAGE =====
    "activity_title": {
        "id": "📋 <b>History &amp; Aktivitas</b>",
        "en": "📋 <b>History &amp; Activity</b>",
    },
    "activity_myinfo": {
        "id": " • <b>Informasi Saya</b>",
        "en": " • <b>My Information</b>",
    },
    "activity_since": {
        "id": "└ 📅 Member sejak: {date}",
        "en": "└ 📅 Member since: {date}",
    },
    "activity_quota": {
        "id": "└ 📥 Kuota hari ini: {remaining}",
        "en": "└ 📥 Today's quota: {remaining}",
    },
    "activity_ref_bonus": {
        "id": "└ 🎁 Bonus referral: {sisa} kuota",
        "en": "└ 🎁 Referral bonus: {sisa} quota",
    },
    "activity_today": {
        "id": "└ 📈 Download hari ini: {count}",
        "en": "└ 📈 Downloads today: {count}",
    },
    "activity_total": {
        "id": "└ 📄 Total download: {count} file",
        "en": "└ 📄 Total downloads: {count} files",
    },
    "activity_queue_title": {
        "id": "📋 <b>Status Antrian</b>",
        "en": "📋 <b>Queue Status</b>",
    },
    "activity_queue_has": {
        "id": "🔢 Posisi kamu: {position}\n👥 Total antrian: {total}",
        "en": "🔢 Your position: {position}\n👥 Total queue: {total}",
    },
    "activity_queue_empty": {
        "id": "Kamu tidak memiliki request dalam antrian.\n👥 Total antrian saat ini: {total}",
        "en": "You have no pending requests.\n👥 Current queue: {total}",
    },
    "activity_recent": {
        "id": "📜 <b>5 File Terakhir</b>",
        "en": "📜 <b>Recent 5 Files</b>",
    },
    "activity_no_history": {
        "id": "<i>Belum ada riwayat download.</i>",
        "en": "<i>No download history yet.</i>",
    },
    "activity_global": {
        "id": " • <b>Statistik Global</b>",
        "en": " • <b>Global Statistics</b>",
    },

    # ===== SHOP PAGE =====
    "shop_title": {
        "id": "🛍️ <b>Scribd Shop</b>",
        "en": "🛍️ <b>Scribd Shop</b>",
    },
    "shop_body": {
        "id": (
            "\n\n⏳ <b>Coming Soon!</b>\n\n"
            "Fitur pembelian akun Scribd premium sedang dalam pengembangan.\n\n"
            "Hubungi CS untuk pembelian akun:\n"
            "⛄️ @GREEBEL"
        ),
        "en": (
            "\n\n⏳ <b>Coming Soon!</b>\n\n"
            "Scribd premium account sales feature is under development.\n\n"
            "Contact CS to purchase:\n"
            "⛄️ @GREEBEL"
        ),
    },

    # ===== SUPPORT PAGE =====
    "support_title": {
        "id": "📞 <b>Bantuan &amp; Support</b>",
        "en": "📞 <b>Help &amp; Support</b>",
    },
    "support_body": {
        "id": (
            "\n\nAda kendala atau pertanyaan?\n"
            "Hubungi customer service kami:\n\n"
            "⛄️ @GREEBEL\n\n"
            "<b>FAQ:</b>\n"
            "❓ <i>Bot lama merespon?</i>\n"
            "→ Ada antrian, tunggu giliranmu\n\n"
            "❓ <i>Download gagal terus?</i>\n"
            "→ Hubungi CS, mungkin cookie expired\n\n"
            "❓ <i>Kuota sudah habis?</i>\n"
            "→ Upgrade atau tunggu reset 00:00 WIB\n\n"
            "❓ <i>Mau kuota gratis?</i>\n"
            "→ Ajak teman lewat menu 🎁 Referral"
        ),
        "en": (
            "\n\nHave any issues or questions?\n"
            "Contact our customer service:\n\n"
            "⛄️ @GREEBEL\n\n"
            "<b>FAQ:</b>\n"
            "❓ <i>Bot is slow?</i>\n"
            "→ There's a queue, wait your turn\n\n"
            "❓ <i>Downloads keep failing?</i>\n"
            "→ Contact CS, cookie may be expired\n\n"
            "❓ <i>Quota used up?</i>\n"
            "→ Upgrade or wait for reset at 00:00 WIB\n\n"
            "❓ <i>Want free quota?</i>\n"
            "→ Invite friends via the 🎁 Referral menu"
        ),
    },

    # ===== PAYMENT FLOW =====
    "pay_confirm_title": {
        "id": "💳 <b>Konfirmasi Pembayaran</b>",
        "en": "💳 <b>Payment Confirmation</b>",
    },
    "pay_confirm_body": {
        "id": (
            "<b>Paket:</b> {emoji} {name}\n"
            "<b>Harga:</b> {price}\n"
            "<b>Durasi:</b> {duration} hari\n"
            "<b>Limit:</b> {limit} download/hari\n\n"
            "Klik tombol di bawah untuk melanjutkan:"
        ),
        "en": (
            "<b>Plan:</b> {emoji} {name}\n"
            "<b>Price:</b> {price}\n"
            "<b>Duration:</b> {duration} days\n"
            "<b>Limit:</b> {limit} downloads/day\n\n"
            "Click the button below to proceed:"
        ),
    },
    "pay_btn_pay": {
        "id": "✅ Bayar Sekarang",
        "en": "✅ Pay Now",
    },
    "pay_loading": {
        "id": "⏳ Membuat invoice pembayaran... Mohon tunggu.",
        "en": "⏳ Creating payment invoice... Please wait.",
    },
    "pay_error": {
        "id": "❌ <b>Gagal membuat invoice!</b>\n\nError: {error}\n\nSilakan coba lagi nanti atau hubungi admin.",
        "en": "❌ <b>Failed to create invoice!</b>\n\nError: {error}\n\nPlease try again later or contact admin.",
    },
    "pay_invoice_title": {
        "id": "💳 <b>Invoice Pembayaran</b>",
        "en": "💳 <b>Payment Invoice</b>",
    },
    "pay_invoice_body": {
        "id": (
            "<b>Paket:</b> {emoji} {name}\n"
            "<b>Harga:</b> {price}\n"
            "<b>Biaya Admin:</b> {fee}\n"
            "<b>Total Bayar:</b> {total}\n\n"
            "<b>Invoice ID:</b> <code>{invoice_id}</code>\n\n"
            "📱 <b>Scan QRIS di atas untuk membayar</b>\n\n"
            "⏰ <b>Expired:</b> {expires} WIB\n\n"
            "Setelah pembayaran berhasil, status akan otomatis diperbarui."
        ),
        "en": (
            "<b>Plan:</b> {emoji} {name}\n"
            "<b>Price:</b> {price}\n"
            "<b>Admin Fee:</b> {fee}\n"
            "<b>Total:</b> {total}\n\n"
            "<b>Invoice ID:</b> <code>{invoice_id}</code>\n\n"
            "📱 <b>Scan the QRIS above to pay</b>\n\n"
            "⏰ <b>Expires:</b> {expires} WIB\n\n"
            "Payment status will update automatically."
        ),
    },
    "pay_btn_check": {
        "id": "🔄 Cek Status Pembayaran",
        "en": "🔄 Check Payment Status",
    },
    "pay_btn_cancel": {
        "id": "❌ Batalkan",
        "en": "❌ Cancel",
    },
    "pay_cancelled": {
        "id": "❌ <b>Pembayaran Dibatalkan</b>\n\nInvoice telah dibatalkan. Ketik /start untuk kembali.",
        "en": "❌ <b>Payment Cancelled</b>\n\nInvoice has been cancelled. Type /start to go back.",
    },
    "pay_cancelled_short": {
        "id": "❌ <b>Upgrade dibatalkan.</b>",
        "en": "❌ <b>Upgrade cancelled.</b>",
    },
    "pay_invalid_tier": {
        "id": "❌ <b>Tier tidak valid.</b>",
        "en": "❌ <b>Invalid tier.</b>",
    },
    "pay_not_found": {
        "id": "❌ <b>Invoice tidak ditemukan atau sudah diproses.</b>",
        "en": "❌ <b>Invoice not found or already processed.</b>",
    },
    "pay_expired": {
        "id": "⏰ <b>Invoice Kedaluwarsa</b>\n\nQRIS pembayaran sudah expired (15 menit).\nKetik /start lalu klik 👑 Upgrade untuk buat invoice baru.",
        "en": "⏰ <b>Invoice Expired</b>\n\nQRIS payment has expired (15 minutes).\nType /start then click 👑 Upgrade to create a new invoice.",
    },
    "pay_pending": {
        "id": "⚠️ <b>Anda memiliki pembayaran yang belum selesai!</b>\n\nSilakan selesaikan pembayaran sebelumnya atau tunggu hingga expired.",
        "en": "⚠️ <b>You have a pending payment!</b>\n\nPlease complete the previous payment or wait for it to expire.",
    },
    "pay_checking": {
        "id": "Mengecek status pembayaran...",
        "en": "Checking payment status...",
    },
    "pay_not_received": {
        "id": "Pembayaran belum diterima. Silakan selesaikan pembayaran.",
        "en": "Payment not received yet. Please complete the payment.",
    },
    "pay_invoice_not_found": {
        "id": "Invoice tidak ditemukan.",
        "en": "Invoice not found.",
    },
    "pay_already_processed": {
        "id": "Pembayaran sudah diproses sebelumnya.",
        "en": "Payment has already been processed.",
    },

    # ===== SHOP =====
    "shop_sold": {"id": "Terjual : {count}pcs", "en": "Sold : {count}pcs"},
    "shop_empty": {"id": "Belum ada produk tersedia.", "en": "No products available."},
    "shop_price": {"id": "Harga", "en": "Price"},
    "shop_stock": {"id": "Stok", "en": "Stock"},
    "shop_sold_label": {"id": "Terjual", "en": "Sold"},
    "shop_not_found": {"id": "Produk tidak ditemukan.", "en": "Product not found."},
    "shop_out_of_stock": {"id": "❌ Stok habis!", "en": "❌ Out of stock!"},
    "shop_checkout_title": {"id": "CHECKOUT PRODUK", "en": "PRODUCT CHECKOUT"},
    "shop_product": {"id": "Produk", "en": "Product"},
    "shop_qty": {"id": "Jumlah", "en": "Quantity"},
    "shop_discount": {"id": "Diskon", "en": "Discount"},
    "shop_minbuy": {"id": "Min. beli", "en": "Min. buy"},
    "shop_desc": {"id": "Deskripsi", "en": "Description"},
    "shop_checkout_hint": {"id": "Atur jumlah lalu lanjut ke pembayaran:", "en": "Set quantity then proceed to payment:"},
    "shop_continue_pay": {"id": "Lanjutkan Pembayaran", "en": "Continue Payment"},
    "shop_pay_confirm_title": {"id": "Konfirmasi Pembayaran", "en": "Payment Confirmation"},
    "shop_pay_waiting": {"id": "Menunggu pembayaran", "en": "Waiting for payment"},
    "shop_pay_method": {"id": "Metode Pembayaran", "en": "Payment Method"},
    "shop_pay_choose": {"id": "Pilih salah satu metode di bawah", "en": "Choose a payment method below"},
    "shop_cancel": {"id": "Batalkan", "en": "Cancel"},
    "shop_creating_qris": {"id": "Sedang membuat QRIS...", "en": "Creating QRIS..."},
    "shop_valid": {"id": "Berlaku", "en": "Valid for"},
    "shop_minutes": {"id": "menit", "en": "minutes"},
    "shop_check_status": {"id": "Cek Status", "en": "Check Status"},
    "shop_manual_qty": {"id": "Ketik jumlah yang mau dibeli (1-{max}):", "en": "Type quantity to buy (1-{max}):"},
    "shop_invalid_qty": {"id": "Jumlah tidak valid. Masukkan angka 1-{max}.", "en": "Invalid quantity. Enter a number 1-{max}."},
    "btn_back": {"id": "Kembali", "en": "Back"},

    # ===== DELIVERY =====
    "delivery_success": {"id": "Pembayaran Berhasil!", "en": "Payment Successful!"},
    "delivery_order": {"id": "Order", "en": "Order"},
    "delivery_account_detail": {"id": "Detail Akun", "en": "Account Details"},
    "delivery_account_num": {"id": "Akun", "en": "Account"},
    "delivery_thanks": {"id": "Terima kasih atas pembeliannya!", "en": "Thank you for your purchase!"},
    "delivery_support": {"id": "Jika terjadi kendala, silakan hubungi admin.", "en": "If you encounter any issues, please contact admin."},
    "delivery_out_of_stock": {"id": "Stok habis untuk pesanan ini. Hubungi admin untuk refund.", "en": "Out of stock for this order. Contact admin for refund."},

    # ===== SNK / TERMS =====
    "delivery_snk": {
        "id": (
            "\n📜 <b>Syarat & Ketentuan</b>\n\n"
            "✅ CARA LOGIN: Gunakan Email & Password.\n"
            "✅ Login: Maksimal 4 Device.\n"
            "✅ Garansi: 25 Hari\n"
            "🔑 SOLUSI JIKA KENA OTP: Ambil kode sendiri di web yopmail.com: "
            "Ketik username email akun ini di sana > Sesuaikan Domain > "
            "Klik Add Inbox atau Panah > Tunggu kode masuk "
            "(bisa delay 3-5 menit, mohon sabar) > Cek email masuk.\n"
            "❌ Dilarang ganti Email/Password\n"
            "❌ Dilarang utik Billing/Payment\n"
            "❌ Dilarang Spam Login-Logout\n\n"
            "<i>(Melanggar = Garansi Hangus)</i>"
        ),
        "en": (
            "\n📜 <b>Terms & Conditions</b>\n\n"
            "✅ HOW TO LOGIN: Use Email & Password.\n"
            "✅ Login: Maximum 4 Devices.\n"
            "✅ Warranty: 25 Days\n"
            "🔑 IF YOU GET OTP: Get the code yourself at yopmail.com: "
            "Type the email username of this account > Match the Domain > "
            "Click Add Inbox or Arrow > Wait for the code "
            "(may take 3-5 minutes, please be patient) > Check inbox.\n"
            "❌ Do NOT change Email/Password\n"
            "❌ Do NOT touch Billing/Payment\n"
            "❌ Do NOT Spam Login-Logout\n\n"
            "<i>(Violation = Warranty Void)</i>"
        ),
    },

    # ===== DOWNLOAD FLOW =====
    "invalid_link": {
        "id": "❌ <b>Link tidak valid!</b>\n\nPastikan link berasal dari Scribd.\nContoh: <code>https://www.scribd.com/doc/123456/Judul-Dokumen</code>",
        "en": "❌ <b>Invalid link!</b>\n\nMake sure the link is from Scribd.\nExample: <code>https://www.scribd.com/doc/123456/Document-Title</code>",
    },
    "banned_notice": {
        "id": "🚫 <b>Akun Anda Telah Diblokir</b>\n\nAnda tidak dapat mengakses bot ini.\nHubungi admin jika merasa ini kesalahan.",
        "en": "🚫 <b>Your Account Has Been Blocked</b>\n\nYou cannot access this bot.\nContact admin if you believe this is a mistake.",
    },
    "cooldown_wait": {
        "id": "⏳ <b>Sabar ya!</b>\n\nKamu baru saja kirim link. Tunggu <b>{seconds} detik</b> lagi sebelum kirim link berikutnya.",
        "en": "⏳ <b>Slow down!</b>\n\nYou just sent a link. Please wait <b>{seconds} seconds</b> before sending the next one.",
    },
    "processing_download": {
        "id": "⏳ <b>Sedang memproses download...</b>\n\nMohon tunggu, proses ini membutuhkan waktu 30-60 detik.",
        "en": "⏳ <b>Processing download...</b>\n\nPlease wait, this process takes 30-60 seconds.",
    },
    "queue_entered": {
        "id": "📋 <b>Request Anda masuk antrian!</b>\n\n🔢 Posisi antrian: {position}\n👥 Total antrian: {total}\n⏱️ Estimasi: ~{est_min}-{est_max} menit\n\nAnda akan mendapat notifikasi saat proses download dimulai.",
        "en": "📋 <b>Your request is queued!</b>\n\n🔢 Queue position: {position}\n👥 Total queue: {total}\n⏱️ Estimated: ~{est_min}-{est_max} min\n\nYou'll be notified when download starts.",
    },
    "queue_update": {
        "id": "📋 <b>Update Antrian</b>\n\n🔢 Posisi antrian Anda: {position}\n👥 Total antrian: {total}\n⏱️ Estimasi: ~{est_min}-{est_max} menit",
        "en": "📋 <b>Queue Update</b>\n\n🔢 Your queue position: {position}\n👥 Total queue: {total}\n⏱️ Estimated: ~{est_min}-{est_max} min",
    },
    "queue_your_turn": {
        "id": "🚀 <b>Giliran Anda!</b>\n\n⏳ Sedang memproses download...\nMohon tunggu, proses ini membutuhkan waktu 30-60 detik.",
        "en": "🚀 <b>Your turn!</b>\n\n⏳ Processing download...\nPlease wait, this process takes 30-60 seconds.",
    },
    "sending_file": {"id": "📤 <b>Mengirim file...</b>", "en": "📤 <b>Sending file...</b>"},
    "already_in_queue": {
        "id": "⚠️ <b>Anda masih memiliki request dalam antrian!</b>\n\n🔢 Posisi antrian: {position}\nHarap tunggu hingga request sebelumnya selesai.",
        "en": "⚠️ <b>You still have a pending request!</b>\n\n🔢 Queue position: {position}\nPlease wait until your previous request is done.",
    },
    "quota_exceeded": {
        "id": f"❌ <b>Kuota Download Habis!</b>\n\nAnda sudah menggunakan {{limit}} kuota download hari ini.\nKuota akan reset pada pukul 00:00 WIB.\n\n💡 <b>Upgrade membership untuk kuota lebih banyak:</b>\n• Daily: {_L_DAILY} file/hari\n• Monthly: {_L_MONTHLY} file/hari\n\nKlik tombol 👑 Upgrade di bawah.",
        "en": f"❌ <b>Download Quota Exceeded!</b>\n\nYou have used all {{limit}} downloads today.\nQuota resets at 00:00 WIB.\n\n💡 <b>Upgrade for more quota:</b>\n• Daily: {_L_DAILY} files/day\n• Monthly: {_L_MONTHLY} files/day\n\nTap the 👑 Upgrade button below.",
    },
    "file_too_large": {
        "id": "❌ <b>File terlalu besar!</b>\n\n📄 File: {filename}\n📦 Ukuran: {size} MB\n\n⚠️ Telegram hanya mendukung pengiriman file maksimal <b>50 MB</b>.\nSilakan coba dokumen lain yang lebih kecil.",
        "en": "❌ <b>File too large!</b>\n\n📄 File: {filename}\n📦 Size: {size} MB\n\n⚠️ Telegram only supports files up to <b>50 MB</b>.\nPlease try a smaller document.",
    },
    "err_cookie_expired": {
        "id": "❌ <b>Gagal download!</b>\n\n🔐 Session login sudah expired.\nBot memerlukan pembaruan cookie oleh admin.\n\n📩 Admin sudah diberitahu.\nSilakan coba lagi dalam beberapa saat.",
        "en": "❌ <b>Download failed!</b>\n\n🔐 Login session expired.\nBot needs cookie update from admin.\n\n📩 Admin has been notified.\nPlease try again later.",
    },
    "err_doc_not_available": {
        "id": "❌ <b>Gagal download!</b>\n\n📄 Dokumen tidak tersedia untuk didownload.\n\nKemungkinan penyebab:\n• Dokumen dihapus oleh pemilik\n• Dokumen dibatasi aksesnya\n• Link tidak valid\n\nSilakan coba link dokumen lain.",
        "en": "❌ <b>Download failed!</b>\n\n📄 Document is not available for download.\n\nPossible reasons:\n• Document deleted by owner\n• Document access restricted\n• Invalid link\n\nPlease try another document link.",
    },
    "err_timeout": {
        "id": "❌ <b>Gagal download!</b>\n\n⏱️ Koneksi timeout.\nServer Scribd tidak merespon.\n\nSilakan coba lagi dalam beberapa menit.",
        "en": "❌ <b>Download failed!</b>\n\n⏱️ Connection timeout.\nScribd server is not responding.\n\nPlease try again in a few minutes.",
    },
    "err_unknown": {
        "id": "❌ <b>Gagal download!</b>\n\nTerjadi kesalahan yang tidak diketahui.\n\nSilakan coba lagi nanti atau hubungi admin.",
        "en": "❌ <b>Download failed!</b>\n\nAn unknown error occurred.\n\nPlease try again later or contact admin.",
    },
    "dl_success": {
        "id": "✅ <b>Download Berhasil!</b>\n📄 {filename}\n📊 Sisa kuota: {remaining}",
        "en": "✅ <b>Download Success!</b>\n📄 {filename}\n📊 Remaining quota: {remaining}",
    },

    # ===== RENEWAL REMINDER (otomatis, ikut bahasa user) =====
    # Data diisi dari DB: {name} username, {tier} nama tier, {days} sisa hari,
    # {expires} tanggal expire (WIB), {total} total download lifetime.
    "renew_h3": {
        "id": "🔔 <b>Reminder Membership</b>\n\nHai {name}, membership <b>{tier}</b> kamu akan berakhir dalam <b>{days} hari</b>.\n\n📅 Berlaku sampai: {expires} WIB\n\nPerpanjang sekarang biar akses download-mu nggak terputus 👇",
        "en": "🔔 <b>Membership Reminder</b>\n\nHi {name}, your <b>{tier}</b> membership will end in <b>{days} days</b>.\n\n📅 Valid until: {expires} WIB\n\nRenew now so your download access doesn't stop 👇",
    },
    "renew_h1": {
        "id": "⚠️ <b>Membership Hampir Habis</b>\n\nHai {name}, membership <b>{tier}</b> kamu tinggal <b>1 hari lagi</b>.\n\n📅 Berlaku sampai: {expires} WIB\n📄 Total download kamu: {total} file\n\nPerpanjang sekarang sebelum kembali ke tier Free 👇",
        "en": "⚠️ <b>Membership Almost Expired</b>\n\nHi {name}, your <b>{tier}</b> membership has <b>1 day left</b>.\n\n📅 Valid until: {expires} WIB\n📄 Your total downloads: {total} files\n\nRenew now before you drop back to Free tier 👇",
    },
    "renew_h0": {
        "id": "🚨 <b>Membership Berakhir Hari Ini</b>\n\nHai {name}, membership <b>{tier}</b> kamu berakhir <b>hari ini</b> ({expires} WIB).\n\nSetelah itu akunmu otomatis turun ke tier Free.\nPerpanjang sekarang untuk tetap dapat kuota lebih 👇",
        "en": "🚨 <b>Membership Ends Today</b>\n\nHi {name}, your <b>{tier}</b> membership ends <b>today</b> ({expires} WIB).\n\nAfter that your account drops to Free tier automatically.\nRenew now to keep your extra quota 👇",
    },
    "renew_btn": {
        "id": "👑 Perpanjang Membership",
        "en": "👑 Renew Membership",
    },
}


def t(key: str, lang: str = "id", **kwargs) -> str:
    """Get translated text. Falls back to ID if key/lang not found."""
    entry = TEXTS.get(key, {})
    text = entry.get(lang, entry.get("id", f"[{key}]"))
    if kwargs:
        text = text.format(**kwargs)
    return text
