"""
Shop Module — Product catalog, checkout, payment, delivery
"""
import math, re, logging
from datetime import datetime, timedelta
from typing import Optional, Dict, List
from dataclasses import dataclass, field

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from src.core.models import get_wib_now, get_wib_datetime_str, bot_data
from src.core.database import db
from src.utils.lang import t

logger = logging.getLogger(__name__)

def _escape_html(text): return str(text).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
def _format_price(a): return f"{a:,}".replace(",",".")
def _slugify(name):
    s = re.sub(r'[^a-z0-9]+', '-', name.lower().strip()).strip('-')
    return s[:40] or 'product'

# ===================== DATA =====================
@dataclass
class ShopProduct:
    id: str
    name: dict = field(default_factory=lambda: {"id": "", "en": ""})  # {"id":"...","en":"..."}
    price: int = 0
    description: dict = field(default_factory=lambda: {"id": "", "en": ""})  # {"id":"...","en":"..."}
    active: bool = True
    stock: list = field(default_factory=list)
    sold_count: int = 0
    created_at: str = ""
    qty_discounts: list = field(default_factory=list)

    def get_name(self, lang="id"):
        if isinstance(self.name, dict): return self.name.get(lang, self.name.get("id", ""))
        return str(self.name)
    def get_desc(self, lang="id"):
        if isinstance(self.description, dict): return self.description.get(lang, self.description.get("id", ""))
        return str(self.description)

class ShopManager:
    """Manager katalog & order shop — wrapper SQLite (compat, API publik tetap).

    Data disimpan di tabel `products` & `shop_orders` (database.py). Tidak ada
    lagi file I/O ke products.json; load()/save() disisakan sebagai no-op untuk
    kompatibilitas dengan pemanggil lama.
    """
    def __init__(self):
        pass

    def load(self):
        # Data auto-loaded oleh Database (SQLite). No-op.
        pass

    def save(self):
        # Persistensi ditangani per-operasi oleh Database. No-op.
        pass

    @staticmethod
    def _row_to_product(d: dict) -> ShopProduct:
        """Konversi row dict (sudah di-decode oleh db) → ShopProduct."""
        return ShopProduct(
            id=d["id"], name=d.get("name", ""), price=d.get("price", 0),
            description=d.get("description", ""), active=d.get("active", True),
            stock=d.get("stock", []), sold_count=d.get("sold_count", 0),
            created_at=d.get("created_at", ""),
            qty_discounts=d.get("qty_discounts", []),
        )

    def get_active_products(self):
        return [self._row_to_product(d) for d in db.get_all_products() if d.get("active", True)]

    def get_all_products(self):
        """Semua produk (termasuk nonaktif) — dipakai admin panel."""
        return [self._row_to_product(d) for d in db.get_all_products()]

    def get_product(self, pid):
        d = db.get_product(pid)
        return self._row_to_product(d) if d else None

    def get_total_sold(self):
        return sum(d.get("sold_count", 0) for d in db.get_all_products())

    def get_shop_summary(self) -> dict:
        """Ringkasan shop buat dashboard admin: {sold, revenue}.

        sold = total pcs terjual (sold_count semua produk).
        revenue = total rupiah dari order berstatus 'delivered'.
        """
        sold = self.get_total_sold()
        revenue = 0
        for o in db.get_all_orders():
            if o.get("status") == "delivered":
                revenue += int(o.get("total", o.get("amount", 0)) or 0)
        return {"sold": sold, "revenue": revenue}

    def _save_product(self, p: ShopProduct):
        db.upsert_product(p.id, p.name, p.price, p.description, p.active,
                          p.stock, p.sold_count, p.created_at, p.qty_discounts)

    def add_product(self, name_id, name_en, price, desc_id="", desc_en=""):
        pid = _slugify(name_id)
        base = pid
        i = 2
        while db.get_product(pid) is not None:
            pid = f"{base}-{i}"; i += 1
        name = {"id": name_id, "en": name_en}
        desc = {"id": desc_id, "en": desc_en}
        p = ShopProduct(id=pid, name=name, price=price, description=desc, created_at=get_wib_datetime_str())
        self._save_product(p); return p

    def update_product(self, pid, **kwargs):
        p = self.get_product(pid)
        if not p: return None
        for k,v in kwargs.items():
            if hasattr(p, k): setattr(p, k, v)
        self._save_product(p); return p

    def add_stock(self, pid, items):
        p = self.get_product(pid)
        if not p: return 0
        p.stock.extend(items); self._save_product(p); return len(items)

    def take_stock(self, pid, qty):
        p = self.get_product(pid)
        if not p or len(p.stock) < qty: return []
        taken = p.stock[:qty]; p.stock = p.stock[qty:]; p.sold_count += qty
        self._save_product(p); return taken

    def delete_product(self, pid):
        return db.delete_product(pid)

    def clear_stock(self, pid):
        p = self.get_product(pid)
        if p:
            count = len(p.stock); p.stock = []; self._save_product(p); return count
        return 0

    def save_order(self, inv_id, data): db.upsert_order(inv_id, data)
    def get_order(self, inv_id): return db.get_order(inv_id)

    def cleanup_old_orders(self, max_age_days=7):
        """Hapus orders expired/cancelled/pending lama. Delivered tetap disimpan."""
        now = datetime.now()
        removed = 0
        for order in db.get_all_orders():
            status = order.get("status", "")
            if status in ("pending", "cancelled", "expired"):
                try:
                    created = datetime.strptime(order.get("created_at", ""), "%Y-%m-%d %H:%M:%S")
                    stale = now - created > timedelta(days=max_age_days)
                except Exception:
                    stale = True  # created_at rusak → anggap lama, buang
                if stale:
                    db.delete_order(order["invoice_id"]); removed += 1
        if removed:
            logger.info(f"🗑️ Cleaned up {removed} old shop orders")
        return removed

    def calc_discount(self, product, qty):
        total = product.price * qty
        disc_amt = 0
        disc_pct = 0
        if product.qty_discounts:
            sorted_d = sorted(product.qty_discounts, key=lambda x: x.get("min_qty",0), reverse=True)
            for d in sorted_d:
                if qty >= d.get("min_qty", 0):
                    disc_pct = d.get("percent", 0)
                    disc_amt = int(total * disc_pct / 100)
                    break
        return total - disc_amt, disc_amt, disc_pct

shop_manager = ShopManager()

# ===================== USER UI =====================
def build_product_list(page=0, lang="id"):
    products = shop_manager.get_active_products()
    per_page = 5
    total_pages = max(1, math.ceil(len(products)/per_page))
    page = max(0, min(page, total_pages-1))
    page_products = products[page*per_page:(page+1)*per_page]
    total_sold = shop_manager.get_total_sold()
    now = get_wib_now()

    text = (f"╭ - - - - - - - - - - - - - - - - - - - - - - - ╮\n"
        f"┊ <b>Produk : SCRIBD</b> (Hal {page+1}/{total_pages})\n"
        f"┊ {t('shop_sold',lang,count=total_sold)}\n"
        f"╰ - - - - - - - - - - - - - - - - - - - - - - - ╯\n")
    if not products:
        text += f"\n💤 {t('shop_empty',lang)}\n"
    else:
        for p in page_products:
            stock = len(p.stock)
            text += (f"╭ - - - - - - - - - - - - - - - - - - - - - - -  ╮\n"
                f"┊ <code>{_escape_html(p.get_name(lang))}</code>\n"
                f"┊ {t('shop_price',lang)}: Rp{_format_price(p.price)} - {t('shop_stock',lang)} : {stock}\n"
                f"┊ ╰➤ {t('shop_sold_label',lang)}: {p.sold_count}pcs\n"
                f"╰ - - - - - - - - - - - - - - - - - - - - - - - ╯\n")
    text += f"╰➤  Refresh at {now.strftime('%H.%M.%S')} WIB"

    kb_rows = []
    for p in page_products:
        kb_rows.append([InlineKeyboardButton(p.get_name(lang), callback_data=f"shop_prod_{p.id}")])
    nav = []
    if total_pages > 1:
        if page > 0: nav.append(InlineKeyboardButton("◀️", callback_data=f"shop_page_{page-1}"))
        if page < total_pages-1: nav.append(InlineKeyboardButton("▶️", callback_data=f"shop_page_{page+1}"))
        if nav: kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(f"🔄 Refresh", callback_data="shop_refresh"),
                    InlineKeyboardButton(f"⬅️ {t('btn_back',lang)}", callback_data="dash_home")])
    return text, InlineKeyboardMarkup(kb_rows)

def build_checkout(pid, qty, lang="id"):
    p = shop_manager.get_product(pid)
    if not p:
        return f"❌ {t('shop_not_found',lang)}", InlineKeyboardMarkup([[InlineKeyboardButton(f"⬅️ {t('btn_back',lang)}", callback_data="dash_shop")]])
    stock = len(p.stock)
    final, disc_amt, disc_pct = shop_manager.calc_discount(p, qty)
    desc = _escape_html(p.description) if p.description else "-"
    max_qty = max(1, stock)

    text = (f"🧾 <b>{t('shop_checkout_title',lang)}</b>\n\n"
        f"• <b>{t('shop_product',lang)}:</b>  {_escape_html(p.get_name(lang))}\n"
        f"• <b>{t('shop_price',lang)}:</b>   Rp {_format_price(p.price)} / pcs\n"
        f"• <b>{t('shop_stock',lang)}:</b>  {stock}\n\n"
        f"━━━━━━━━━━━━━━\n"
        f"• <b>{t('shop_qty',lang)}:</b>  {qty} pcs\n")
    if disc_pct > 0:
        text += f"• <b>{t('shop_discount',lang)}:</b>  -{disc_pct}% = -Rp {_format_price(disc_amt)}\n"
    text += (f"• <b>Total:</b>   Rp {_format_price(final)}\n"
        f"• <b>{t('shop_desc',lang)}:</b>  {_escape_html(p.get_desc(lang)) or '-'}\n"
        f"━━━━━━━━━━━━━━\n\n"
        f"{t('shop_checkout_hint',lang)}")

    # Qty buttons: [-1] [Nx] [+1] / [-5] [📋] [+5]
    kb = [
        [InlineKeyboardButton("-1", callback_data=f"shop_qty_{pid}_{max(1,qty-1)}" if qty > 1 else "noop"),
         InlineKeyboardButton(f"{qty}x", callback_data="noop"),
         InlineKeyboardButton("+1", callback_data=f"shop_qty_{pid}_{min(max_qty,qty+1)}" if qty < max_qty else "noop")],
        [InlineKeyboardButton("-5", callback_data=f"shop_qty_{pid}_{max(1,qty-5)}" if qty > 5 else "noop"),
         InlineKeyboardButton("📋", callback_data=f"shop_manual_{pid}"),
         InlineKeyboardButton("+5", callback_data=f"shop_qty_{pid}_{min(max_qty,qty+5)}" if qty+5 <= max_qty else "noop")],
        [InlineKeyboardButton(f"✅ {t('shop_continue_pay',lang)}", callback_data=f"shop_confirm_{pid}_{qty}")],
        [InlineKeyboardButton(f"⬅️ {t('btn_back',lang)}", callback_data="dash_shop")],
    ]
    return text, InlineKeyboardMarkup(kb)

def build_payment_confirm(pid, qty, lang="id"):
    p = shop_manager.get_product(pid)
    if not p: return "", None
    final, disc_amt, disc_pct = shop_manager.calc_discount(p, qty)
    text = (f"🧾 <b>{t('shop_pay_confirm_title',lang)}</b>\n\n"
        f"Status: {t('shop_pay_waiting',lang)} ⏳\n"
        f"• {t('shop_product',lang)}: {_escape_html(p.get_name(lang))}\n"
        f"• {t('shop_price',lang)}: Rp {_format_price(p.price)} / pcs\n"
        f"• {t('shop_qty',lang)}: {qty} pcs\n")
    if disc_pct > 0:
        text += f"• 🏷️ {t('shop_discount',lang)}: -{disc_pct}% = -Rp {_format_price(disc_amt)}\n"
    text += (f"<b>Total: Rp {_format_price(final)}</b>\n\n"
        f"<b>{t('shop_pay_method',lang)}</b>\n"
        f"{t('shop_pay_choose',lang)}:")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📱 QRIS", callback_data=f"shop_pay_{pid}_{qty}")],
        [InlineKeyboardButton(f"❌ {t('shop_cancel',lang)}", callback_data="dash_shop")],
    ])
    return text, kb

# ===================== CALLBACK HANDLER =====================
async def shop_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    user_id = query.from_user.id
    lang = bot_data.get_user_lang(user_id)

    if data == "noop":
        await query.answer(); return

    async def _edit(text, kb):
        try: await query.edit_message_caption(caption=text, parse_mode='HTML', reply_markup=kb)
        except Exception:
            try: await query.edit_message_text(text, parse_mode='HTML', reply_markup=kb)
            except Exception: pass

    if data in ("dash_shop", "shop_refresh"):
        if data == "shop_refresh":
            await query.answer("🔄 Refreshed!")
        else:
            await query.answer()
        text, kb = build_product_list(0, lang)
        await _edit(text, kb)

    elif data.startswith("shop_page_"):
        await query.answer()
        page = int(data.split("_")[-1])
        text, kb = build_product_list(page, lang)
        await _edit(text, kb)

    elif data.startswith("shop_prod_"):
        pid = data.replace("shop_prod_","")
        p = shop_manager.get_product(pid)
        if not p:
            await query.answer(t('shop_not_found',lang), show_alert=True); return
        if len(p.stock) == 0:
            await query.answer(f"❌ {p.get_name(lang)} - {t('shop_out_of_stock',lang)}", show_alert=True); return
        await query.answer()
        text, kb = build_checkout(pid, 1, lang)
        await _edit(text, kb)

    elif data.startswith("shop_qty_"):
        await query.answer()
        parts = data.replace("shop_qty_","").rsplit("_",1)
        pid, qty = parts[0], int(parts[1])
        text, kb = build_checkout(pid, qty, lang)
        await _edit(text, kb)

    elif data.startswith("shop_confirm_"):
        await query.answer()
        parts = data.replace("shop_confirm_","").rsplit("_",1)
        pid, qty = parts[0], int(parts[1])
        text, kb = build_payment_confirm(pid, qty, lang)
        if text: await _edit(text, kb)

    elif data.startswith("shop_pay_"):
        parts = data.replace("shop_pay_","").rsplit("_",1)
        pid, qty = parts[0], int(parts[1])
        await _handle_shop_payment(query, context, pid, qty, lang)

    elif data.startswith("shop_manual_"):
        await query.answer()
        pid = data.replace("shop_manual_","")
        context.user_data["awaiting"] = f"shop_manual_qty_{pid}"
        p = shop_manager.get_product(pid)
        max_qty = len(p.stock) if p else 1
        await _edit(f"✏️ {t('shop_manual_qty',lang, max=max_qty)}", InlineKeyboardMarkup(
            [[InlineKeyboardButton(f"⬅️ {t('btn_back',lang)}", callback_data=f"shop_prod_{pid}")]]))

async def _handle_shop_payment(query, context, pid, qty, lang):
    from src.payments.payment import payment_manager, PendingPayment, format_price
    p = shop_manager.get_product(pid)
    if not p: await query.answer(t('shop_not_found',lang), show_alert=True); return
    if len(p.stock) < qty: await query.answer(t('shop_out_of_stock',lang), show_alert=True); return

    user_id = query.from_user.id
    chat_id = query.message.chat_id
    final, _, _ = shop_manager.calc_discount(p, qty)

    try:
        await query.edit_message_text(f"⏳ <b>{t('shop_creating_qris',lang)}</b>", parse_mode='HTML', reply_markup=InlineKeyboardMarkup([]))
    except Exception:
        try: await query.edit_message_caption(caption=f"⏳ <b>{t('shop_creating_qris',lang)}</b>", parse_mode='HTML', reply_markup=InlineKeyboardMarkup([]))
        except Exception: pass

    description = f"{p.get_name('id')} x{qty}"
    result = await _create_shop_invoice(final, description)
    if not result["success"]:
        text, kb = build_checkout(pid, qty, lang)
        try: await query.edit_message_text(f"❌ QRIS Error\n\n{text}", parse_mode='HTML', reply_markup=kb)
        except Exception: pass
        return

    inv_id = result["invoice_id"]
    shop_manager.save_order(inv_id, {"product_id":pid,"product_name":p.get_name("id"),"quantity":qty,
        "total":final,"user_id":user_id,"chat_id":chat_id,"status":"pending","created_at":get_wib_datetime_str()})

    payment = PendingPayment(invoice_id=inv_id, user_id=user_id, chat_id=chat_id,
        message_id=query.message.message_id, tier="shop", amount=final,
        total_payment=result.get("total_payment",final),
        qris_url=result.get("qris_url",""), qris_string="",
        gateway_signature=result.get("gateway_signature",""),
        created_at=get_wib_datetime_str(), expires_at=result["expires_at"])
    payment_manager.add_payment(payment)

    invoice_text = (f"🧾 <b>INVOICE</b>\n\n🆔 Order: <code>{inv_id}</code>\n"
        f"• {t('shop_product',lang)}: {_escape_html(p.get_name(lang))}\n• {t('shop_qty',lang)}: {qty} pcs\n"
        f"• <b>TOTAL: Rp {_format_price(result.get('total_payment',final))}</b>\n\n"
        f"⏱️ Status: {t('shop_pay_waiting',lang)}\n⏰ {t('shop_valid',lang)}: 15 {t('shop_minutes',lang)}")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🔄 {t('shop_check_status',lang)}", callback_data=f"check_{inv_id}")],
        [InlineKeyboardButton(f"❌ {t('shop_cancel',lang)}", callback_data=f"cancel_{inv_id}")]])

    # KlikQRIS memberi gambar QR langsung (qris_url) — pakai apa adanya
    qr_url = result.get("qris_url","")
    if qr_url:
        try:
            await query.message.delete()
        except Exception: pass
        try:
            from src.core.handlers import bot_instance
            sent_msg = await bot_instance.send_photo(chat_id=chat_id, photo=qr_url, caption=invoice_text, parse_mode='HTML', reply_markup=kb)
            # Update message_id supaya bisa di-delete saat payment selesai
            payment.message_id = sent_msg.message_id
            payment_manager.save()
        except Exception as e:
            logger.error(f"QRIS photo error: {e}")
            from src.core.handlers import bot_instance
            sent_msg = await bot_instance.send_message(chat_id=chat_id, text=invoice_text, parse_mode='HTML', reply_markup=kb)
            payment.message_id = sent_msg.message_id
            payment_manager.save()

async def _create_shop_invoice(total, description=""):
    """Buat invoice QRIS shop via KlikQRIS. Return dict standar."""
    import random, string
    from src.core.config import INVOICE_PREFIX, INVOICE_EXPIRY_MINUTES
    from src.payments.payment import create_klikqris_invoice
    date_str = datetime.now().strftime("%Y%m%d")
    rand = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
    order_id = f"{INVOICE_PREFIX}-{date_str}-{rand}"

    result = await create_klikqris_invoice(order_id, total, description or f"Order {order_id}")
    if not result.get("success"):
        return {"success": False, "error": result.get("error", "KlikQRIS error")}

    data = result["data"]
    # Parse expired_at dari KlikQRIS jika ada, fallback INVOICE_EXPIRY_MINUTES
    try:
        ea = data.get("expired_at", "")
        if ea:
            dt = datetime.fromisoformat(ea.replace("Z", "+00:00"))
            expires = dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            expires = (datetime.now() + timedelta(minutes=INVOICE_EXPIRY_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        expires = (datetime.now() + timedelta(minutes=INVOICE_EXPIRY_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")

    return {
        "success": True,
        "invoice_id": order_id,
        "qris_url": data.get("qris_url", ""),
        "total_payment": data.get("total_payment", total),
        "expires_at": expires,
        "gateway_signature": data.get("signature", ""),
    }

# ===================== DELIVERY =====================
async def deliver_shop_order(invoice_id, bot):
    order = shop_manager.get_order(invoice_id)
    if not order: return False
    pid, qty = order["product_id"], order["quantity"]
    user_id, chat_id = order["user_id"], order["chat_id"]
    lang = bot_data.get_user_lang(user_id)
    items = shop_manager.take_stock(pid, qty)
    if not items:
        await bot.send_message(chat_id=chat_id, text=f"❌ {t('delivery_out_of_stock',lang)}\n<code>{invoice_id}</code>", parse_mode='HTML')
        return False
    order["status"] = "delivered"; order["delivered_at"] = get_wib_datetime_str(); order["items"] = items
    shop_manager.save_order(invoice_id, order)
    db.increment_products_sold(qty)  # atomik via SQLite (satu sumber kebenaran)

    # Get product name in user's language
    p = shop_manager.get_product(pid)
    prod_name = p.get_name(lang) if p else order.get('product_name','')

    text = (f"✅ <b>{t('delivery_success',lang)}</b>\n\n"
        f"🧾 {t('delivery_order',lang)}: <code>{invoice_id}</code>\n"
        f"📦 {t('shop_product',lang)}: {_escape_html(prod_name)}\n"
        f"📊 {t('shop_qty',lang)}: {len(items)} pcs\n\n"
        f"━━━━━━━━━━━━━━\n"
        f"📋 <b>{t('delivery_account_detail',lang)}:</b>\n\n")
    for i, item in enumerate(items, 1):
        parts = item.split("|", 1)
        if len(parts) == 2:
            text += (f"<b>{t('delivery_account_num',lang)} #{i}</b>\n"
                f"📧 Email: <code>{_escape_html(parts[0].strip())}</code>\n"
                f"🔑 Password: <code>{_escape_html(parts[1].strip())}</code>\n\n")
        else:
            text += f"<b>{t('delivery_account_num',lang)} #{i}</b>\n📋 <code>{_escape_html(item)}</code>\n\n"
    text += (f"━━━━━━━━━━━━━━\n"
        f"🙏 {t('delivery_thanks',lang)}\n"
        f"{t('delivery_support',lang)}\n"
        f"{t('delivery_snk',lang)}")
    try: await bot.send_message(chat_id=chat_id, text=text, parse_mode='HTML')
    except Exception as e: logger.error(f"Delivery error: {e}")

    from src.core.config import ADMIN_ID
    try: await bot.send_message(chat_id=ADMIN_ID, text=f"🛍️ <b>Pesanan Terkirim!</b>\n\n🆔 <code>{invoice_id}</code>\n👤 <code>{user_id}</code>\n📦 {_escape_html(order.get('product_name',''))}\n📊 {qty} pcs\n💰 Rp {_format_price(order['total'])}", parse_mode='HTML')
    except Exception: pass
    return True

# ===================== MANUAL QTY HANDLER =====================
async def handle_shop_manual_qty(update, context, pid):
    text_input = update.message.text.strip()
    lang = bot_data.get_user_lang(update.effective_user.id)
    p = shop_manager.get_product(pid)
    if not p: return
    max_qty = len(p.stock)
    try:
        qty = int(text_input)
        if qty < 1 or qty > max_qty:
            await update.message.reply_text(f"❌ {t('shop_invalid_qty',lang, min=1, max=max_qty)}", parse_mode='HTML')
            return
    except ValueError:
        await update.message.reply_text(f"❌ {t('shop_invalid_qty',lang, min=1, max=max_qty)}", parse_mode='HTML')
        return
    text, kb = build_checkout(pid, qty, lang)
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=kb)
