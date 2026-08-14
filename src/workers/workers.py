"""
Selenium Worker Pool
====================
Multi-worker untuk download paralel dari Scribd.
Menggantikan single-threaded Selenium yang jadi bottleneck.
"""

import os
import time
import glob
import shutil
import asyncio
import logging
from datetime import datetime
from typing import Optional, Tuple
from concurrent.futures import ThreadPoolExecutor

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from src.core.config import SCRIBD_SESSION_COOKIE, SCRIBD_UBTC_COOKIE
from src.workers.cookie_rotator import cookie_rotator
from src.core.models import bot_data, normalize_scribd_url, DownloadError

logger = logging.getLogger(__name__)

# ================= SCRIBD COOKIE =================

def get_current_cookie() -> str:
    """Ambil cookie aktif dari rotator."""
    return cookie_rotator.get_current_value()

def get_ubtc_cookie() -> str:
    """Ambil UBTC cookie."""
    return SCRIBD_UBTC_COOKIE


class SeleniumWorker:
    """Satu instance Chrome yang jalan di thread terpisah."""

    def __init__(self, worker_id: int):
        self.worker_id = worker_id
        self.driver: Optional[webdriver.Chrome] = None
        self._create_driver()

    def _create_driver(self):
        """Buat Chrome instance dengan penghematan memori."""
        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--disable-gpu")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--window-size=1280,720")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-extensions")
        options.add_argument("--disable-images")
        options.add_argument("--disable-notifications")
        options.add_argument("--disable-popup-blocking")
        options.add_argument("--disable-translate")
        options.add_argument("--no-first-run")
        options.add_argument("--no-zygote")
        options.add_argument("--disable-setuid-sandbox")
        options.add_argument("--disable-background-networking")
        options.add_argument("--disable-default-apps")
        options.add_argument("--disable-sync")
        options.add_argument("--disable-web-resources")
        # Redam spam log Chrome di Windows (GPU/GCM/TensorFlow/absl) — ini pesan
        # bawaan Chromium, bukan error bot. --log-level=3 = FATAL only.
        options.add_argument("--log-level=3")
        options.add_argument("--disable-logging")
        options.add_argument("--silent")
        options.add_argument("--disable-gpu-shader-disk-cache")
        options.add_argument("--disable-features=Translate,OptimizationHints,MediaRouter,GCM,WebGPU,Vulkan")
        options.add_argument("--use-gl=disabled")
        options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
        options.add_experimental_option("useAutomationExtension", False)
        prefs = {
            "download.default_directory": "/tmp/empty",
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "plugins.always_open_pdf_externally": True,
            "profile.managed_default_content_settings.images": 2,
        }
        options.add_experimental_option("prefs", prefs)

        try:
            # Buang stderr chromedriver+Chrome ke devnull supaya spam Chromium
            # (GPU/GCM/TensorFlow/absl) tak membanjiri log bot.
            from selenium.webdriver.chrome.service import Service
            service = Service(log_output=os.devnull)
            self.driver = webdriver.Chrome(options=options, service=service)
            self.driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            logger.info(f"Worker {self.worker_id}: Chrome ready")
            # Suntik cookie Scribd sekali di awal (model standby: browser siap +
            # cookie sudah nempel sebelum ada request). _injected_cookie mencatat
            # cookie yang sedang terpasang supaya bisa re-inject bila admin ganti.
            self._injected_cookie = None
            self._inject_cookies()
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Gagal buat Chrome - {e}")
            self.driver = None

    @staticmethod
    def _current_cookie_value() -> str:
        """Nilai cookie _scribd_session aktif: dari DB (via bot_data) atau fallback."""
        return bot_data.cookie_session or SCRIBD_SESSION_COOKIE

    def _inject_cookies(self):
        """Pasang cookie Scribd ke browser.

        Cookie hanya bisa di-set SETELAH browser membuka domain scribd.com
        (aturan Selenium). Dipanggil sekali saat worker start, dan lagi bila
        cookie berubah (admin update via panel). Mencatat cookie yang dipasang
        di self._injected_cookie agar tak perlu re-inject kalau tidak berubah.
        """
        if not self.driver:
            return
        session_val = self._current_cookie_value()
        ubtc_val = bot_data.cookie_ubtc or SCRIBD_UBTC_COOKIE
        try:
            # Harus ada domain scribd dulu sebelum add_cookie.
            if "scribd.com" not in (self.driver.current_url or ""):
                self.driver.get("https://www.scribd.com")
                time.sleep(2)
            cookies_to_set = [
                {'name': '_scribd_session', 'value': session_val, 'domain': '.scribd.com', 'path': '/'},
                {'name': 'scribd_ubtc', 'value': ubtc_val, 'domain': '.scribd.com', 'path': '/'},
            ]
            for cookie in cookies_to_set:
                try:
                    self.driver.add_cookie(cookie)
                except Exception as e:
                    logger.warning(f"Worker {self.worker_id}: gagal set cookie '{cookie['name']}': {e}")
            self._injected_cookie = session_val
            logger.info(f"Worker {self.worker_id}: cookie Scribd terpasang")
        except Exception as e:
            logger.warning(f"Worker {self.worker_id}: gagal inject cookie: {e}")

    def is_alive(self) -> bool:
        """Cek apakah Chrome masih jalan."""
        if not self.driver:
            return False
        try:
            self.driver.current_url
            return True
        except Exception:
            return False

    def restart(self):
        """Restart Chrome kalau crash."""
        try:
            if self.driver:
                self.driver.quit()
        except Exception:
            pass
        self._create_driver()

    def download(self, url: str, download_dir: str) -> Tuple[Optional[str], DownloadError]:
        """Download file dari Scribd."""
        if not self.is_alive():
            self.restart()
            if not self.is_alive():
                return None, DownloadError.UNKNOWN

        try:
            return self._do_download(url, download_dir)
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Download error - {e}")
            return None, DownloadError.UNKNOWN

    def _do_download(self, url: str, download_dir: str) -> Tuple[Optional[str], DownloadError]:
        """Logika download utama."""
        driver = self.driver
        normalized_url = normalize_scribd_url(url)

        # Cookie sudah dipasang saat worker start. Kalau admin ganti cookie via
        # panel, DB berubah → re-inject sebelum buka dokumen agar pakai yang baru.
        if self._injected_cookie != self._current_cookie_value():
            logger.info(f"Worker {self.worker_id}: cookie berubah, re-inject")
            self._inject_cookies()

        # Set download directory
        prefs = {"download.default_directory": download_dir}
        driver.execute_cdp_cmd("Page.setDownloadBehavior", {
            "behavior": "allow",
            "downloadPath": download_dir
        })

        driver.get(normalized_url)
        time.sleep(3)

        # Cek cookie expired
        if self._check_login_required():
            cookie_rotator.report_failure()
            return None, DownloadError.COOKIE_EXPIRED

        # Cek tombol download
        if not self._click_download_button():
            return None, DownloadError.DOCUMENT_NOT_AVAILABLE

        # Tunggu download selesai
        file_path = self._wait_for_download(download_dir, timeout=120)
        if file_path:
            # Report success ke cookie rotator
            cookie_rotator.report_success()
            return file_path, DownloadError.SUCCESS

        return None, DownloadError.TIMEOUT

    def _check_login_required(self) -> bool:
        """Cek apakah halaman minta login."""
        try:
            body = self.driver.find_element(By.TAG_NAME, "body").text.lower()
            return "sign in" in body or "log in" in body or "subscribe" in body
        except Exception:
            return False

    def _click_download_button(self) -> bool:
        """Klik alur download Scribd (2 langkah).

        Scribd butuh DUA klik: (1) tombol 'Download' di toolbar yang membuka
        dialog pilihan format, lalu (2) tombol 'Download document' DI DALAM
        dialog yang benar-benar memicu unduhan file. Sebelumnya hanya langkah
        (1) yang diklik → dialog terbuka tapi file tak pernah turun → timeout.
        """
        opened = self._click_first_download()
        if not opened:
            return False

        # Langkah 2: klik tombol konfirmasi di dalam dialog format.
        confirmed = self._click_dialog_confirm()
        return confirmed

    def _click_first_download(self) -> bool:
        """Langkah 1: buka dialog format lewat tombol Download di toolbar."""
        selectors = [
            (By.CSS_SELECTOR, '[data-e2e="multi-format-download-button"]'),
            (By.CSS_SELECTOR, 'button[id^="radix-"]'),
            (By.XPATH, "//button[normalize-space()='Download']"),
            (By.XPATH, "//button[@aria-label='Download']"),
        ]

        for selector in selectors:
            try:
                elements = self.driver.find_elements(*selector)
                for btn in elements:
                    text = btn.text.strip().lower()
                    if btn.is_displayed() and btn.is_enabled() and 'download' in text and 'free' not in text:
                        self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                        time.sleep(0.5)
                        btn.click()
                        time.sleep(2)
                        return True
            except Exception:
                continue

        # Fallback: cari via JavaScript
        try:
            result = self.driver.execute_script("""
                const btns = document.querySelectorAll('button');
                for (let btn of btns) {
                    const text = btn.textContent.trim().toLowerCase();
                    if (text === 'download' && !text.includes('free')) {
                        btn.click();
                        return true;
                    }
                }
                return false;
            """)
            if result:
                time.sleep(2)
                return True
        except Exception:
            pass

        return False

    def _click_dialog_confirm(self) -> bool:
        """Langkah 2: pilih PDF → klik 'Download document' di dialog format.

        Dialog Scribd BUKAN [role=dialog] standar (Selenium tak mendeteksinya),
        tapi tombol 'Download document' selalu ada di DOM setelah langkah 1.
        Jadi tak perlu menunggu [role=dialog]; langsung tunggu tombol finalnya
        muncul (jauh lebih cepat), pilih format PDF bila ada, lalu klik.
        """
        # Tunggu tombol final muncul = bukti dialog format sudah terbuka.
        try:
            WebDriverWait(self.driver, 8).until(
                EC.presence_of_element_located(
                    (By.XPATH, "//a[contains(., 'Download document')] | //button[contains(., 'Download document')]")
                )
            )
        except Exception:
            # Tombol tak muncul → dokumen mungkin langsung mengunduh / tak tersedia.
            logger.info(f"Worker {self.worker_id}: tombol 'Download document' tak muncul, lanjut tunggu unduhan")
            return True

        # Pilih format PDF via dropdown (kalau ada).
        try:
            dropdown = self.driver.find_element(By.CSS_SELECTOR, 'button[role="combobox"]')
            dropdown.click()
            time.sleep(1)
            pdf_option = WebDriverWait(self.driver, 4).until(
                EC.element_to_be_clickable((By.XPATH, "//button[@role='option' and contains(., 'PDF')]"))
            )
            pdf_option.click()
            time.sleep(1)
            logger.info(f"Worker {self.worker_id}: format PDF dipilih")
        except Exception:
            pass  # dropdown tak ada → pakai format default

        # Klik tombol final 'Download document' (elemennya <a>; fallback <button>).
        for selector in [
            (By.XPATH, "//a[contains(., 'Download document')]"),
            (By.XPATH, "//button[contains(., 'Download document')]"),
        ]:
            try:
                elem = WebDriverWait(self.driver, 5).until(
                    EC.element_to_be_clickable(selector)
                )
                if elem.is_displayed():
                    elem.click()
                    logger.info(f"Worker {self.worker_id}: klik 'Download document' (final)")
                    time.sleep(2)
                    return True
            except Exception:
                continue

        # Fallback JS: klik elemen apa pun berteks persis 'download document'.
        try:
            clicked = self.driver.execute_script("""
                const els = document.querySelectorAll('a, button');
                for (let el of els) {
                    if (el.textContent.trim().toLowerCase() === 'download document') {
                        el.click();
                        return true;
                    }
                }
                return false;
            """)
            if clicked:
                logger.info(f"Worker {self.worker_id}: klik 'Download document' (final, via JS)")
                time.sleep(2)
                return True
        except Exception:
            pass

        logger.warning(f"Worker {self.worker_id}: tombol 'Download document' final tak ditemukan")
        return False

    def _wait_for_download(self, download_dir: str, timeout: int = 120) -> Optional[str]:
        """Tunggu file selesai didownload."""
        start = time.time()
        while time.time() - start < timeout:
            files = glob.glob(os.path.join(download_dir, '*'))
            completed = [f for f in files if not (
                f.endswith('.crdownload') or f.endswith('.tmp') or
                f.endswith('.png') or os.path.basename(f).startswith('error_')
            )]

            if completed:
                latest = max(completed, key=os.path.getctime)
                ext = os.path.splitext(latest)[1].lower()
                if ext in ['.pdf', '.docx', '.doc', '.txt', '.pptx', '.ppt', '.xlsx', '.xls']:
                    size1 = os.path.getsize(latest)
                    time.sleep(2)
                    size2 = os.path.getsize(latest)
                    if size1 == size2 and size1 > 0:
                        return latest

            time.sleep(2)

        return None

    def quit(self):
        """Tutup Chrome."""
        try:
            if self.driver:
                self.driver.quit()
        except Exception:
            pass
