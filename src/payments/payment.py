"""
Payment Gateway — KlikQRIS Integration
=======================================
Menggantikan Pakasir dengan KlikQRIS.

Flow (callback utama + polling fallback):
  create_klikqris_invoice (kirim callback_url) → user scan qris_url →
  [JALUR UTAMA] webhook /webhook/klikqris → double-verify via API status →
                dispatch_to_main_loop → on_payment_completed (aktivasi)
  [FALLBACK]    payment_auto_watcher (polling) menyelesaikan bila webhook
                tidak terpanggil. Keduanya idempoten (guard status==pending).

API KlikQRIS:
- Create: POST https://klikqris.com/api/qris/create
- Status: GET  https://klikqris.com/api/qris/status/{order_id}
- Webhook: POST dari KlikQRIS ke /webhook/klikqris

Catatan: KlikQRIS mengembalikan GAMBAR QR (qris_url), BUKAN string QRIS mentah.
"""

import json
import logging
import asyncio
import aiohttp
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from dataclasses import dataclass, field

from flask import Flask, request, jsonify

from src.core.config import (
    KLIKQRIS_API_KEY,
    KLIKQRIS_MERCHANT_ID,
    WEBHOOK_HOST,
    WEBHOOK_PORT,
    WEBHOOK_PATH,
    WEBHOOK_URL,
    MEMBERSHIP_PRICES,
    MEMBERSHIP_DURATION,
    INVOICE_EXPIRY_MINUTES,
    INVOICE_PREFIX,
    TIER_NAMES,
    TIER_EMOJI,
    DOWNLOAD_LIMITS,
    MembershipTier,
)
from src.core.database import db

logger = logging.getLogger(__name__)

# ================= PAYMENT DATA =================

@dataclass
class PendingPayment:
    """Data pembayaran yang pending."""
    invoice_id: str
    user_id: int
    chat_id: int
    message_id: int
    tier: str
    amount: int
    total_payment: int
    created_at: str
    expires_at: str
    qris_url: str = ""
    qris_string: str = ""
    gateway_signature: str = ""
    status: str = "pending"


# ================= EVENT LOOP DISPATCH (thread-safe) =================
# Webhook Flask jalan di thread daemon terpisah; coroutine (bot.send_message,
# on_payment_completed) harus dieksekusi di event loop asyncio utama tempat
# python-telegram-bot berjalan. Kita simpan reference loop utama dan submit
# coroutine via asyncio.run_coroutine_threadsafe (cara resmi & thread-safe).

_main_loop: Optional[asyncio.AbstractEventLoop] = None


def set_main_loop(loop: asyncio.AbstractEventLoop):
    """Simpan reference event loop utama (dipanggil dari post_init di main.py)."""
    global _main_loop
    _main_loop = loop
    logger.info("✅ Main event loop reference tersimpan untuk webhook dispatch")


def dispatch_to_main_loop(coro):
    """
    Submit coroutine dari thread lain (Flask webhook) ke event loop utama.
    Fire-and-forget: thread pemanggil tidak memblokir. Jika loop belum siap,
    coroutine di-drop dan polling fallback (payment_auto_watcher) yang menyelesaikan.
    """
    if _main_loop is None or not _main_loop.is_running():
        logger.error("⚠️ Main loop belum siap — webhook coro di-drop, andalkan polling fallback")
        try:
            coro.close()
        except Exception:
            pass
        return

    future = asyncio.run_coroutine_threadsafe(coro, _main_loop)

    def _log_exc(fut):
        try:
            exc = fut.exception()
            if exc:
                logger.error(f"Webhook coroutine error: {exc}")
        except Exception:
            pass

    future.add_done_callback(_log_exc)


# ================= PAKASIR API (LAMA) → KLIKQRIS =================

def _to_int_amount(value, default: int = 0) -> int:
    """
    Konversi nominal dari KlikQRIS ke int yang aman.
    KlikQRIS kadang mengirim string desimal (mis. "2134.00") atau float,
    jadi int(value) langsung bisa crash. Bulatkan via float dulu.
    """
    if value is None or value == "":
        return int(default)
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return int(default)


async def create_klikqris_invoice(order_id: str, amount: int, description: str) -> Dict[str, Any]:
    """
    Buat invoice QRIS via KlikQRIS API.
    Return: { success, data: { qris_url, qris_string, amount, fee, total_payment, expired_at } }
    """
    if not KLIKQRIS_API_KEY or KLIKQRIS_API_KEY == "GANTI_DENGAN_API_KEY":
        return {"success": False, "error": "KlikQRIS API Key belum dikonfigurasi di config.py"}

    if not KLIKQRIS_MERCHANT_ID or KLIKQRIS_MERCHANT_ID == "GANTI_DENGAN_MERCHANT_ID":
        return {"success": False, "error": "KlikQRIS Merchant ID belum dikonfigurasi di config.py"}

    try:
        async with aiohttp.ClientSession() as session:
            payload = {
                "order_id": order_id,
                "id_merchant": KLIKQRIS_MERCHANT_ID,
                "amount": int(amount),
                "keterangan": description,
            }
            # callback_url: arahkan webhook KlikQRIS ke endpoint kita (jalur utama).
            # WEBHOOK_URL sudah termasuk path /webhook/klikqris.
            if WEBHOOK_URL:
                payload["callback_url"] = WEBHOOK_URL

            headers = {
                "Content-Type": "application/json",
                "x-api-key": KLIKQRIS_API_KEY,
                "id_merchant": KLIKQRIS_MERCHANT_ID,
            }

            async with session.post(
                "https://klikqris.com/api/qris/create",
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                body = await resp.json()

                if resp.status in (200, 201):
                    data = body.get("data", body)
                    # KlikQRIS memberi GAMBAR QR (qris_url / qris_image),
                    # BUKAN string QRIS mentah. Jangan generate QR dari qris_url.
                    # Nominal dari KlikQRIS bisa berupa string desimal ("2134.00")
                    # atau float — normalkan ke int lewat _to_int_amount.
                    total = _to_int_amount(
                        data.get("total_amount", data.get("total_payment", amount)),
                        default=amount,
                    )
                    amt = _to_int_amount(data.get("amount", amount), default=amount)
                    return {
                        "success": True,
                        "data": {
                            "qris_url": data.get("qris_url", data.get("qris_image", "")),
                            "qris_string": "",
                            "amount": amt,
                            "fee": max(0, total - amt) if total else _to_int_amount(data.get("fee", 0)),
                            "total_payment": total,
                            "expired_at": data.get("expired_at", ""),
                            "signature": data.get("signature", ""),
                        },
                    }
                else:
                    return {
                        "success": False,
                        "error": body.get("message", body.get("error", f"HTTP {resp.status}")),
                    }
    except Exception as e:
        logger.error(f"KlikQRIS create error: {e}")
        return {"success": False, "error": str(e)}


async def check_klikqris_status(order_id: str) -> Dict[str, Any]:
    """
    Cek status pembayaran KlikQRIS.
    Return: { success, status: 'pending'|'completed'|'expired', data }
    """
    if not KLIKQRIS_API_KEY or not KLIKQRIS_MERCHANT_ID:
        return {"success": False, "error": "KlikQRIS credential belum dikonfigurasi"}

    try:
        async with aiohttp.ClientSession() as session:
            headers = {
                "x-api-key": KLIKQRIS_API_KEY,
                "id_merchant": KLIKQRIS_MERCHANT_ID,
            }
            url = f"https://klikqris.com/api/qris/status/{order_id}"

            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                body = await resp.json()
                data = body.get("data", body)
                raw_status = str(data.get("status", "")).upper()

                if raw_status in ("SUCCESS", "PAID"):
                    status = "completed"
                elif raw_status in ("EXPIRED", "CANCEL", "CANCELLED"):
                    status = "expired"
                else:
                    status = "pending"

                return {"success": True, "status": status, "data": data}
    except Exception as e:
        logger.error(f"KlikQRIS status check error: {e}")
        return {"success": False, "error": str(e)}


# ================= PAYMENT MANAGER =================

class PaymentManager:
    """Manager untuk operasi payment."""

    def __init__(self):
        self.payments: Dict[str, PendingPayment] = {}
        self.user_payments: Dict[int, str] = {}  # user_id -> invoice_id
        # User yang SEDANG dalam proses create_payment (antara cek pending dan
        # simpan payment). Mencegah TOCTOU: user klik upgrade 2x cepat → dua
        # koroutine lolos cek "belum ada pending" sebelum salah satu tersimpan,
        # lalu dapat 2 invoice. Cek-lalu-tambah di set ini atomik antar-await
        # (single event loop). Lihat bug #20.
        self._creating: set = set()
        self._load_pending()

    def _load_pending(self):
        """Load pending payments dari database ke memori saat startup.

        PENTING: payment_manager.payments adalah dict in-memory. Tanpa reload ini,
        invoice yang masih pending akan HILANG saat bot restart — webhook cari
        order → tidak ketemu → 404, dan polling fallback juga buta. Akibatnya user
        yang bayar setelah restart tidak pernah diaktivasi. Reload dari SQLite
        (sumber kebenaran) memperbaiki ini; guard idempoten di webhook/polling
        tetap mencegah aktivasi ganda.
        """
        try:
            rows = db.get_pending_payments()
            loaded = 0
            for r in rows:
                payment = PendingPayment(
                    invoice_id=r["invoice_id"],
                    user_id=r.get("user_id") or 0,
                    chat_id=r.get("user_id") or 0,   # chat_id tak dikolomkan; default = user_id (chat privat)
                    message_id=0,                     # message_id in-memory only; hilang saat restart (tak fatal)
                    tier=r.get("tier") or "",
                    amount=r.get("amount") or 0,
                    total_payment=r.get("total_payment") or 0,
                    qris_url=r.get("qris_url") or "",
                    qris_string=r.get("qris_string") or "",
                    gateway_signature=r.get("gateway_signature") or "",
                    created_at=r.get("created_at") or "",
                    expires_at=r.get("expires_at") or "",
                    status=r.get("status") or "pending",
                )
                self.payments[payment.invoice_id] = payment
                # Hanya membership (bukan shop) yang menempati slot single-pending user.
                if payment.tier != "shop":
                    self.user_payments[payment.user_id] = payment.invoice_id
                loaded += 1
            if loaded:
                logger.info(f"♻️ Reload {loaded} pending payment dari DB (tahan restart)")
        except Exception as e:
            logger.error(f"Error loading pending payments: {e}")

    async def create_payment(self, user_id: int, tier: str, chat_id: int, message_id: int) -> Dict[str, Any]:
        """Buat payment baru + invoice KlikQRIS."""
        # Cek apakah sudah ada pending payment
        existing = self.get_user_pending_payment(user_id)
        if existing:
            return {"success": False, "error": "Anda sudah memiliki pembayaran yang pending"}

        # Guard anti double-invoice (#20): tolak bila user ini SEDANG membuat
        # invoice lain (klik 2x cepat). Cek-lalu-tambah di bawah bersifat atomik
        # karena tak ada await di antaranya (single event loop).
        if user_id in self._creating:
            return {"success": False, "error": "Pembuatan invoice sedang diproses, tunggu sebentar"}

        amount = MEMBERSHIP_PRICES.get(tier, 0)
        if amount == 0:
            return {"success": False, "error": "Tier tidak valid"}

        self._creating.add(user_id)
        try:
            # Generate order_id
            import random, string
            date_str = datetime.now().strftime("%Y%m%d")
            rand = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
            order_id = f"{INVOICE_PREFIX}-{date_str}-{rand}"

            description = f"Upgrade {TIER_NAMES.get(tier, tier)} - {order_id}"

            # Create invoice via KlikQRIS
            result = await create_klikqris_invoice(order_id, amount, description)
            if not result.get("success"):
                return result

            data = result["data"]
            now = datetime.now()
            expires_at = now + timedelta(minutes=INVOICE_EXPIRY_MINUTES)

            # Parse expired_at dari response KlikQRIS jika ada
            if data.get("expired_at"):
                try:
                    # Format dari KlikQRISO: "2024-01-01T00:00:00Z" atau ISO
                    expired_str = data["expired_at"].replace("Z", "+00:00")
                    expires_at = datetime.fromisoformat(expired_str)
                except Exception:
                    pass

            # Simpan payment
            payment = PendingPayment(
                invoice_id=order_id,
                user_id=user_id,
                chat_id=chat_id,
                message_id=message_id,
                tier=tier,
                amount=data.get("amount", amount),
                total_payment=data.get("total_payment", amount),
                qris_url=data.get("qris_url", ""),
                qris_string=data.get("qris_string", ""),
                gateway_signature=data.get("signature", ""),
                created_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                expires_at=expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            )

            self.payments[order_id] = payment
            self.user_payments[user_id] = order_id

            # Simpan ke database
            db.create_payment(
                invoice_id=order_id,
                user_id=user_id,
                tier=tier,
                amount=payment.amount,
                total_payment=payment.total_payment,
                qris_url=payment.qris_url,
                qris_string=payment.qris_string,
                status="pending",
                created_at=payment.created_at,
                expires_at=payment.expires_at,
                raw_response=json.dumps(data),
                gateway_signature=payment.gateway_signature,
            )

            return {
                "success": True,
                "invoice_id": order_id,
                "qris_url": payment.qris_url,
                "qris_string": payment.qris_string,
                "amount": payment.amount,
                "total_payment": payment.total_payment,
                "fee": data.get("fee", 0),
                "expires_at": payment.expires_at,
                "gateway_signature": payment.gateway_signature,
            }
        finally:
            # Selalu lepas guard, baik sukses maupun gagal, agar user bisa
            # mencoba lagi bila pembuatan invoice gagal.
            self._creating.discard(user_id)

    def get_payment(self, invoice_id: str) -> Optional[PendingPayment]:
        """Ambil payment berdasarkan invoice_id."""
        return self.payments.get(invoice_id)

    def get_user_pending_payment(self, user_id: int) -> Optional[PendingPayment]:
        """Ambil pending payment user."""
        inv_id = self.user_payments.get(user_id)
        if inv_id:
            payment = self.payments.get(inv_id)
            if payment and payment.status == "pending":
                return payment
        return None

    def complete_payment(self, invoice_id: str) -> bool:
        """Tandai payment completed."""
        payment = self.payments.get(invoice_id)
        if payment and payment.status == "pending":
            payment.status = "completed"
            self.user_payments.pop(payment.user_id, None)
            db.complete_payment(invoice_id)
            return True
        return False

    def revert_to_pending(self, invoice_id: str) -> bool:
        """Kembalikan payment 'completed' → 'pending' (untuk retry aktivasi).

        Kebalikan complete_payment: pulihkan status in-memory + daftarkan lagi
        ke user_payments, dan revert baris DB. Dipakai bila aktivasi membership
        gagal setelah complete_payment() — poller (payment_auto_watcher) akan
        mengulang aktivasi lewat guard idempoten status=='pending'.
        """
        payment = self.payments.get(invoice_id)
        if payment and payment.status == "completed":
            payment.status = "pending"
            self.user_payments[payment.user_id] = invoice_id
            db.revert_payment_pending(invoice_id)
            return True
        return False

    def cancel_payment(self, invoice_id: str) -> bool:
        """Batalkan payment."""
        payment = self.payments.get(invoice_id)
        if payment and payment.status == "pending":
            payment.status = "cancelled"
            self.user_payments.pop(payment.user_id, None)
            db.cancel_payment(invoice_id)
            return True
        return False

    def expire_payment(self, invoice_id: str) -> bool:
        """Tandai payment expired."""
        payment = self.payments.get(invoice_id)
        if payment and payment.status == "pending":
            payment.status = "expired"
            self.user_payments.pop(payment.user_id, None)
            db.expire_payment(invoice_id)
            return True
        return False

    def add_payment(self, payment: PendingPayment):
        """
        Daftarkan payment yang sudah dibuat (dipakai shop yang membuat invoice sendiri).
        Simpan ke memori + DB. Untuk membership, create_payment() sudah menyimpan.
        """
        self.payments[payment.invoice_id] = payment
        # Shop order (tier="shop") boleh berjalan berdampingan dgn membership,
        # jadi jangan timpa user_payments (single pending membership) untuk shop.
        if payment.tier != "shop":
            self.user_payments[payment.user_id] = payment.invoice_id

        # Persist ke DB jika belum ada
        if not db.get_payment(payment.invoice_id):
            db.create_payment(
                invoice_id=payment.invoice_id,
                user_id=payment.user_id,
                tier=payment.tier,
                amount=payment.amount,
                total_payment=payment.total_payment,
                qris_url=payment.qris_url,
                qris_string=payment.qris_string,
                status=payment.status,
                created_at=payment.created_at,
                expires_at=payment.expires_at,
                gateway_signature=payment.gateway_signature,
            )

    def get_pending_payments(self) -> list:
        """Ambil semua payment yang masih pending (untuk polling watcher)."""
        return [p for p in self.payments.values() if p.status == "pending"]

    def save(self):
        """
        Persist perubahan payment. Field yang berubah setelah create biasanya
        hanya message_id (in-memory only — cukup untuk delete/edit message).
        Status disimpan langsung oleh complete/expire/cancel_payment.
        No-op DB write karena sumber kebenaran status ada di method masing-masing.
        """
        pass

    def cleanup_old_payments(self, max_age_days: int = 7) -> int:
        """Hapus payment expired/cancelled lama dari memori + DB."""
        removed = 0
        cutoff = datetime.now() - timedelta(days=max_age_days)
        ids_to_remove = []
        for inv_id, p in self.payments.items():
            if p.status in ("expired", "cancelled"):
                try:
                    created = datetime.strptime(p.created_at, "%Y-%m-%d %H:%M:%S")
                    if created < cutoff:
                        ids_to_remove.append(inv_id)
                except Exception:
                    ids_to_remove.append(inv_id)
        for inv_id in ids_to_remove:
            del self.payments[inv_id]
            removed += 1

        # Bersihkan juga dari DB (independen dari memori)
        try:
            db.cleanup_old_payments(max_age_days=max_age_days)
        except Exception as e:
            logger.error(f"cleanup_old_payments DB error: {e}")

        return removed


# Global instance
payment_manager = PaymentManager()


# ================= WEBHOOK SIGNATURE (best-effort) =================

def verify_webhook_signature(incoming: str, stored: str) -> bool:
    """
    Verifikasi signature webhook KlikQRIS (best-effort, constant-time compare).
    Skema signature webhook TIDAK terdokumentasi resmi dan bisa berbeda dari
    signature response create. Return False saat mismatch/kosong TANPA menolak
    webhook — keamanan nyata dijamin double-verify via check_klikqris_status.
    """
    if not incoming or not stored:
        return False
    import hmac
    return hmac.compare_digest(str(incoming), str(stored))


# ================= WEBHOOK SUCCESS HANDLER (double-verify) =================

async def _handle_webhook_success(order_id: str):
    """
    Dipanggil dari thread webhook via dispatch_to_main_loop (berjalan di loop utama).
    WAJIB double-verify status ke API KlikQRIS (anti-spoof) sebelum aktivasi.
    """
    payment = payment_manager.get_payment(order_id)
    if not payment or payment.status != "pending":
        return  # idempotent: sudah diproses / tidak dikenal

    # Double-verify authoritative via API (kredensial merchant)
    result = await check_klikqris_status(order_id)
    if not (result.get("success") and result.get("status") == "completed"):
        logger.warning(f"Webhook SUCCESS tapi verify API gagal untuk {order_id}: {result.get('status')}")
        return

    # Guard idempoten sekali lagi sebelum aktivasi
    current = payment_manager.get_payment(order_id)
    if not current or current.status != "pending":
        return

    payment_manager.complete_payment(order_id)

    # Import di sini untuk hindari circular import (handlers ↔ payment)
    from src.core.handlers import on_payment_completed, MembershipActivationError
    try:
        await on_payment_completed(current)
    except MembershipActivationError as e:
        # Aktivasi gagal setelah completed → revert ke pending supaya poller
        # (payment_auto_watcher) mencoba lagi. Admin sudah dialert di dalam.
        payment_manager.revert_to_pending(order_id)
        logger.error(f"Aktivasi via webhook gagal, di-revert ke pending: order={order_id}: {e}")
        return
    logger.info(f"✅ Webhook verified & activated: order={order_id}")


# ================= FLASK WEBHOOK =================

app = Flask(__name__)


@app.route("/health")
def health_check():
    """Health check endpoint."""
    try:
        from src.core.database import db
        from src.core.models import download_queue
        import src.main as main

        stats = db.get_stats()
        queue_total = download_queue.get_total()
        workers_alive = sum(1 for w in main.workers if w.is_alive())

        status = {
            "status": "healthy" if workers_alive > 0 else "degraded",
            "timestamp": datetime.now().isoformat(),
            "stats": stats,
            "queue": {
                "total": queue_total,
                "processing": download_queue.is_processing,
            },
            "workers": {
                "alive": workers_alive,
                "total": len(main.workers),
            },
        }

        # Alert jika ada masalah
        if workers_alive == 0:
            status["status"] = "critical"
            status["error"] = "No workers alive!"
        elif queue_total > 50:
            status["warning"] = f"Queue too long: {queue_total}"

        code = 200 if status["status"] == "healthy" else 503
        return jsonify(status), code
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route(WEBHOOK_PATH, methods=["POST"])
def klikqris_webhook():
    """
    Handle webhook callback dari KlikQRIS (JALUR UTAMA).
    Payload: { data: { order_id, amount, total_amount, status, signature, created_at } }
    (bisa juga flat tanpa 'data'). Alur:
      parse → cek order → amount guard → signature best-effort → dispatch async
    Aktivasi sesungguhnya + double-verify dilakukan di _handle_webhook_success
    yang di-submit ke event loop utama. Webhook balas cepat.
    """
    try:
        body = request.get_json(silent=True)
        if not body:
            return jsonify({"success": False, "error": "No data"}), 400

        data = body.get("data", body)
        order_id = data.get("order_id") or data.get("reference")
        status = str(data.get("status", "")).upper()
        amount = data.get("total_amount") or data.get("amount")
        signature = data.get("signature")

        if not order_id:
            return jsonify({"success": False, "error": "order_id required"}), 400

        payment = payment_manager.get_payment(order_id)
        if not payment:
            return jsonify({"success": False, "error": "Order not found"}), 404

        # Idempoten: sudah tidak pending → cukup ack
        if payment.status != "pending":
            return jsonify({"success": True, "duplicate": True})

        # Amount guard: total dari KlikQRIS bisa >= karena unique code.
        # Nominal bisa string desimal ("2134.00") → normalkan via _to_int_amount.
        paid = _to_int_amount(amount)
        expected = _to_int_amount(payment.total_payment)
        if paid and expected and paid < expected:
            logger.warning(f"⚠️ Amount mismatch webhook {order_id}: {paid} < {expected}")
            return jsonify({"success": False, "error": "Amount mismatch"}), 400

        # Signature best-effort (log-only, tidak hard-fail)
        if signature and payment.gateway_signature:
            if not verify_webhook_signature(signature, payment.gateway_signature):
                logger.warning(f"⚠️ KlikQRIS signature mismatch order={order_id} — lanjut via double-verify")

        logger.info(f"[WEBHOOK] klikqris order={order_id} status={status} amount={amount or '-'}")

        if status in ("SUCCESS", "PAID", "COMPLETED"):
            # Submit ke event loop utama untuk double-verify + aktivasi
            dispatch_to_main_loop(_handle_webhook_success(order_id))
        elif status in ("EXPIRED", "CANCEL", "CANCELLED", "FAILED"):
            payment_manager.expire_payment(order_id)

        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Webhook error: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


_server_started = False


def _serve_webhook():
    """Jalankan server WSGI untuk webhook.

    Utamakan waitress (WSGI production-grade: multi-thread, tahan beban, tidak
    nge-hang seperti dev server Flask). Kalau waitress tak terpasang, fallback
    ke app.run() Flask supaya bot tetap jalan (mis. server RDP belum
    `pip install waitress`).
    """
    try:
        from waitress import serve
        logger.info(f"🌐 Webhook via waitress (production) di port {WEBHOOK_PORT}")
        serve(app, host="0.0.0.0", port=WEBHOOK_PORT, threads=8, _quiet=True)
    except ImportError:
        logger.warning(
            "waitress tidak terpasang — fallback ke Flask dev server. "
            "Untuk production, jalankan: pip install waitress"
        )
        app.run(host="0.0.0.0", port=WEBHOOK_PORT, debug=False, use_reloader=False)
    except Exception as e:
        logger.error(f"Webhook server error: {e}")


def start_webhook_server():
    """Start webhook di thread terpisah (idempotent — aman dipanggil berkali-kali)."""
    global _server_started
    if _server_started:
        return
    _server_started = True

    from threading import Thread
    thread = Thread(target=_serve_webhook, daemon=True)
    thread.start()
    logger.info(f"🌐 Webhook server thread started (port {WEBHOOK_PORT})")


# ================= HELPERS =================

def format_price(amount: int) -> str:
    """Format angka ke Rupiah."""
    return f"Rp {amount:,.0f}".replace(",", ".")


def get_tier_info(tier: str) -> Dict[str, str]:
    """Ambil info tier untuk display."""
    return {
        "name": TIER_NAMES.get(tier, tier),
        "emoji": TIER_EMOJI.get(tier, "⭐"),
        "limit": str(DOWNLOAD_LIMITS.get(tier, 1)),
    }


# CATATAN: generate_qr_url (quickchart) DIHAPUS — KlikQRIS memberi gambar QR
# langsung (qris_url), jadi QR tidak perlu di-generate ulang dari string.
