"""
Path Anchor — Sumber Kebenaran Lokasi Folder
=============================================
Semua path folder (data, assets, logs, downloads) dihitung dari lokasi FILE ini
(via __file__), BUKAN dari os.getcwd(). Jadi path selalu benar apa pun direktori
tempat bot dijalankan.

Layout:
  <PROJECT_ROOT>/
    src/paths.py   <- file ini
    data/          <- *.json (sumber migrasi) + bot_data.db
    assets/        <- banner.jpg
    logs/          <- bot.log
    downloads/     <- hasil download sementara
    .env           <- rahasia & setelan
"""

import os

# src/paths.py -> src/ -> PROJECT_ROOT
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DATA_DIR = os.path.join(PROJECT_ROOT, "data")
ASSETS_DIR = os.path.join(PROJECT_ROOT, "assets")
LOGS_DIR = os.path.join(PROJECT_ROOT, "logs")
DOWNLOAD_DIR = os.path.join(PROJECT_ROOT, "downloads")
ENV_FILE = os.path.join(PROJECT_ROOT, ".env")
