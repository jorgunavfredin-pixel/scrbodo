"""
Selenium Downloader
===================
Berisi logic download file dari Scribd menggunakan Selenium.
"""

import os
import time
import glob
import logging

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from src.core.config import SCRIBD_SESSION_COOKIE, SCRIBD_UBTC_COOKIE
from src.core.models import bot_data, normalize_scribd_url, extract_doc_id, DownloadError, get_wib_datetime_str

logger = logging.getLogger(__name__)

# ================= CEK STATUS SUBSCRIPTION SCRIBD =================

def check_subscription_status() -> dict:
    """
    Cek status subscription Scribd via halaman account.
    Returns dict: {status, plan, expires_date, raw_text}
    Handles both Indonesian and English page text.
    """
    logger.info("🔍 Mengecek status subscription Scribd...")
    
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    # Redam spam log Chrome (GPU/GCM/TensorFlow/absl) — bukan error.
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--silent")
    chrome_options.add_argument("--disable-features=Translate,OptimizationHints,MediaRouter,GCM,WebGPU,Vulkan")
    chrome_options.add_argument("--use-gl=disabled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])

    driver = None
    result = {"status": "unknown", "plan": "", "expires_date": "", "raw_text": ""}

    try:
        from selenium.webdriver.chrome.service import Service
        service = Service(log_output=os.devnull)
        driver = webdriver.Chrome(options=chrome_options, service=service)
        driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        # Set cookies
        driver.get("https://www.scribd.com")
        time.sleep(2)
        
        cookies_to_set = [
            {'name': '_scribd_session', 'value': bot_data.cookie_session or SCRIBD_SESSION_COOKIE, 'domain': '.scribd.com', 'path': '/'},
            {'name': 'scribd_ubtc', 'value': bot_data.cookie_ubtc or SCRIBD_UBTC_COOKIE, 'domain': '.scribd.com', 'path': '/'}
        ]
        for cookie in cookies_to_set:
            try:
                driver.add_cookie(cookie)
            except Exception:
                pass
        
        # Buka halaman account
        driver.get("https://www.scribd.com/your-account")
        time.sleep(3)
        
        page_text = driver.find_element(By.TAG_NAME, "body").text
        result["raw_text"] = page_text[:1000]  # simpan 1000 char pertama untuk debug
        
        # Simpan raw_text ke bot_data untuk debugging
        bot_data.subscription_raw_text = page_text[:1000]
        
        # Cek apakah belum login
        if "Sign in" in page_text and "your-account" not in driver.current_url:
            result["status"] = "cookie_expired"
            logger.warning("⚠️ Cookie expired saat cek subscription")
            return result
        
        page_lower = page_text.lower()
        
        import re
        
        # ============ CARI TANGGAL EXPIRED ============
        # Cari semua pattern tanggal yang mungkin muncul di halaman
        expires_date = ""
        
        date_patterns = [
            # "ends on 3/8/2026" atau "berakhir pada 8/3/2026" (konteks subscription)
            (r'(?:ends?\s+on|berakhir\s+pada|expires?\s+on|expires?\s+at)\s+(\d{1,2})/(\d{1,2})/(\d{4})', 'mdy'),
            # "ends on March 8, 2026" atau "berakhir pada 8 Maret 2026"
            (r'(?:ends?\s+on|berakhir\s+pada|expires?\s+on)\s+(\w+)\s+(\d{1,2}),?\s+(\d{4})', 'named'),
            # "berakhir pada 8 Maret 2026" (format ID: tanggal dulu)
            (r'(?:ends?\s+on|berakhir\s+pada|expires?\s+on)\s+(\d{1,2})\s+(\w+)\s+(\d{4})', 'dmy_named'),
            # Standalone tanggal di sekitar kata subscription/langganan (multiline)
            (r'(\d{1,2})/(\d{1,2})/(\d{4})', 'mdy_standalone'),
        ]
        
        month_names = {
            'january': 1, 'february': 2, 'march': 3, 'april': 4,
            'may': 5, 'june': 6, 'july': 7, 'august': 8,
            'september': 9, 'october': 10, 'november': 11, 'december': 12,
            'januari': 1, 'februari': 2, 'maret': 3, 'april': 4,
            'mei': 5, 'juni': 6, 'juli': 7, 'agustus': 8,
            'september': 9, 'oktober': 10, 'november': 11, 'desember': 12,
        }
        
        for pattern, fmt in date_patterns:
            matches = list(re.finditer(pattern, page_text, re.IGNORECASE | re.DOTALL))
            for match in matches:
                groups = match.groups()
                try:
                    if fmt == 'mdy':
                        month, day, year = int(groups[0]), int(groups[1]), int(groups[2])
                        expires_date = f"{year}-{month:02d}-{day:02d}"
                    elif fmt == 'named':
                        month = month_names.get(groups[0].lower(), 0)
                        day, year = int(groups[1]), int(groups[2])
                        if month > 0:
                            expires_date = f"{year}-{month:02d}-{day:02d}"
                    elif fmt == 'dmy_named':
                        day = int(groups[0])
                        month = month_names.get(groups[1].lower(), 0)
                        year = int(groups[2])
                        if month > 0:
                            expires_date = f"{year}-{month:02d}-{day:02d}"
                    elif fmt == 'mdy_standalone':
                        # Hanya ambil jika dekat kata subscription/langganan/ends/berakhir
                        context_start = max(0, match.start() - 200)
                        context = page_text[context_start:match.end()].lower()
                        if any(kw in context for kw in ['subscription', 'langganan', 'ends', 'berakhir', 'expires']):
                            month, day, year = int(groups[0]), int(groups[1]), int(groups[2])
                            if year > 2020:  # sanity check
                                expires_date = f"{year}-{month:02d}-{day:02d}"
                except Exception:
                    pass
                
                if expires_date:
                    break
            if expires_date:
                break
        
        # ============ CARI NAMA PLAN ============
        plan = ""
        # Prioritas: cari nama plan spesifik dulu
        known_plans = ['Basic', 'Standard', 'Premium', 'Plus', 'Unlimited', 'Free Trial']
        for plan_name in known_plans:
            if plan_name.lower() in page_lower:
                plan = plan_name
                break
        
        # ============ TENTUKAN STATUS ============
        if expires_date:
            from datetime import datetime as dt_cls
            try:
                exp = dt_cls.strptime(expires_date, "%Y-%m-%d")
                today = dt_cls.now()
                if exp >= today:
                    result["status"] = "active"
                else:
                    result["status"] = "expired"
            except Exception:
                result["status"] = "active"
        elif any(kw in page_lower for kw in ['active', 'aktif', 'your subscription', 'langganan anda', 'manage subscription']):
            result["status"] = "active"
        elif any(kw in page_lower for kw in ['cancelled', 'dibatalkan', 'expired']):
            result["status"] = "expired"
        
        result["plan"] = plan
        result["expires_date"] = expires_date
        
        logger.info(f"✅ Subscription: status={result['status']}, plan={plan}, expires={expires_date}")
        
    except Exception as e:
        logger.error(f"❌ Error cek subscription: {e}")
        result["status"] = "error"
    finally:
        if driver:
            driver.quit()
    
    return result

# ================= L O G I C   S E L E N I U M =================

def download_via_click(url: str, download_dir: str) -> tuple:
    """
    Download file dari Scribd
    Returns: (file_path, error_type)
    """
    logger.info(f"🚀 Memulai proses Download ke {download_dir}...")
    
    if not os.path.exists(download_dir):
        os.makedirs(download_dir)
    
    normalized_url = normalize_scribd_url(url)
    doc_id = extract_doc_id(url)
    logger.info(f"📎 URL dinormalisasi: {normalized_url}")
    
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    
    prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "plugins.always_open_pdf_externally": True,
        "safebrowsing.enabled": True
    }
    chrome_options.add_experimental_option("prefs", prefs)
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option('useAutomationExtension', False)

    driver = None
    
    try:
        driver = webdriver.Chrome(options=chrome_options)
        driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        # Set cookies
        logger.info("🍪 Setting up cookies...")
        driver.get("https://www.scribd.com")
        time.sleep(2)
        
        cookies_to_set = [
            {'name': '_scribd_session', 'value': bot_data.cookie_session or SCRIBD_SESSION_COOKIE, 'domain': '.scribd.com', 'path': '/'},
            {'name': 'scribd_ubtc', 'value': bot_data.cookie_ubtc or SCRIBD_UBTC_COOKIE, 'domain': '.scribd.com', 'path': '/'}
        ]
        
        for cookie in cookies_to_set:
            try:
                driver.add_cookie(cookie)
            except Exception as e:
                logger.warning(f"⚠️ Gagal set cookie '{cookie['name']}': {e}")
        
        # Buka dokumen
        logger.info(f"🔗 Membuka: {normalized_url}")
        driver.get(normalized_url)
        time.sleep(3)
        
        # Handle cookie banner
        try:
            for xpath in ["//button[contains(text(), 'Accept All')]", "//button[contains(text(), 'Accept')]"]:
                try:
                    btn = WebDriverWait(driver, 3).until(EC.element_to_be_clickable((By.XPATH, xpath)))
                    btn.click()
                    time.sleep(1)
                    break
                except Exception:
                    continue
        except Exception:
            pass

        # CEK COOKIE EXPIRED - Cari tombol Sign in
        try:
            sign_in_elements = driver.find_elements(By.XPATH, "//button[contains(text(), 'Sign in')]")
            sign_in_visible = any(elem.is_displayed() for elem in sign_in_elements) if sign_in_elements else False
            
            # Cek juga apakah ada elemen yang menunjukkan belum login
            login_prompt = driver.find_elements(By.XPATH, "//*[contains(text(), 'Sign up') or contains(text(), 'Log in')]")
            login_visible = any(elem.is_displayed() for elem in login_prompt) if login_prompt else False
            
            if sign_in_visible or login_visible:
                logger.warning("⚠️ Cookie expired! Tombol Sign in terdeteksi.")
                return None, DownloadError.COOKIE_EXPIRED
        except Exception as e:
            logger.warning(f"Error cek login status: {e}")

        # Klik tombol download utama
        logger.info("🖱️ Mencari tombol Download Utama...")
        
        main_dl_selectors = [
            (By.CSS_SELECTOR, '[data-e2e="multi-format-download-button"]'),
            (By.CSS_SELECTOR, 'button[id^="radix-"]'),
            (By.XPATH, "//button[normalize-space()='Download']"),
            (By.XPATH, "//button[@aria-label='Download']"),
        ]
        
        main_dl_btn = None
        for selector in main_dl_selectors:
            try:
                elements = driver.find_elements(*selector)
                for elem in elements:
                    text = elem.text.strip().lower()
                    if elem.is_displayed() and elem.is_enabled() and 'download' in text and 'free' not in text:
                        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", elem)
                        time.sleep(0.5)
                        elem.click()
                        main_dl_btn = elem
                        logger.info("✅ Tombol Utama diklik!")
                        break
                if main_dl_btn:
                    break
            except Exception:
                continue
        
        if not main_dl_btn:
            try:
                result = driver.execute_script("""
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
                    main_dl_btn = True
            except Exception:
                pass
        
        if not main_dl_btn:
            logger.error("❌ Tombol Download tidak ditemukan - dokumen mungkin tidak tersedia")
            return None, DownloadError.DOCUMENT_NOT_AVAILABLE

        time.sleep(2)

        # Handle popup format
        try:
            popup = WebDriverWait(driver, 10).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, '[role="dialog"]'))
            )
            time.sleep(1)
            
            # CEK LAGI COOKIE EXPIRED di popup
            popup_text = popup.text.lower()
            if 'sign in' in popup_text or 'sign up' in popup_text or 'subscribe' in popup_text:
                logger.warning("⚠️ Cookie expired! Popup login terdeteksi.")
                return None, DownloadError.COOKIE_EXPIRED
            
            # Pilih PDF
            try:
                dropdown = driver.find_element(By.CSS_SELECTOR, 'button[role="combobox"]')
                dropdown.click()
                time.sleep(1)
                
                pdf_option = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH, "//button[@role='option' and contains(., 'PDF')]"))
                )
                pdf_option.click()
                time.sleep(1)
            except Exception:
                pass

            # Klik download final
            for selector in [(By.XPATH, "//a[contains(text(), 'Download document')]"),
                           (By.XPATH, "//div[@role='dialog']//a[contains(., 'Download')]"),
                           (By.CSS_SELECTOR, '[role="dialog"] a')]:
                try:
                    elem = WebDriverWait(driver, 5).until(EC.element_to_be_clickable(selector))
                    if elem.is_displayed():
                        elem.click()
                        break
                except Exception:
                    continue

        except Exception as e:
            logger.warning(f"⚠️ Error popup: {e}")

        # Monitor download
        logger.info("⏳ Menunggu file selesai didownload...")
        start_time = time.time()
        timeout = 120
        
        while time.time() - start_time < timeout:
            files = glob.glob(os.path.join(download_dir, '*'))
            if files:
                completed_files = [f for f in files if not (
                    f.endswith(".crdownload") or f.endswith(".tmp") or 
                    f.endswith(".png") or os.path.basename(f).startswith("error_")
                )]
                
                if completed_files:
                    latest_file = max(completed_files, key=os.path.getctime)
                    file_ext = os.path.splitext(latest_file)[1].lower()
                    
                    if file_ext in ['.pdf', '.docx', '.doc', '.txt', '.pptx', '.ppt', '.xlsx', '.xls']:
                        initial_size = os.path.getsize(latest_file)
                        time.sleep(2)
                        final_size = os.path.getsize(latest_file)
                        
                        if initial_size == final_size and final_size > 0:
                            logger.info(f"🎉 Download Selesai: {latest_file}")
                            return latest_file, DownloadError.SUCCESS
            
            time.sleep(2)
        
        logger.error("❌ Timeout")
        return None, DownloadError.TIMEOUT

    except Exception as e:
        logger.error(f"❌ Error Selenium: {str(e)}")
        return None, DownloadError.UNKNOWN
    finally:
        if driver:
            driver.quit()
